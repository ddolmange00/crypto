# S12 enrollment QA — 2026-09-11

담당: 테스트 구현·검증. Lead 소스와 소유 파일을 분리했습니다. 제품 소스·계획은 수정하지 않았습니다. 사용 절차: root-cause-trace, safe-probe. 현재 실제 생성자/함수/기존 복구 분기를 읽고 TEMP SQLite 하니스로 검증했습니다.

**결과: 최종 신규 회귀 29개 통과.** r4에서 제품 Python 소스 329개 해시가 실행 전후 동일합니다. 기존 mock 호환성 5개도 직전 소스(r3/compat3)에서 통과했습니다. 그 이후 lead가 context token 결합 검증을 추가했으며 r4는 이 최종 소스에서 실행했습니다. 이 결과는 기능 계약 증거이며 historical 경제 성과 증거가 아닙니다.

## 수정 파일

- `tests/auto_trade/app/test_entry_execution.py`: 실제 성공 표본 7개와 실패한 birth의 분모 대사, 양쪽 DB 재개방 후 실제 비용 소비자의 `statistics=None` / `passive_measurement_cohort_incomplete=1`, 승인→birth 중단과 원본 보존, hard-aggressive 부적격, legacy 문맥 누락 시 taker 체결·보호 유지. 기존 `UnavailableStore.sample_cohort`와 oracle mock 두 곳에 명시적 keyword `expectations=()` 및 빈 기대 목록 assertion을 추가했습니다. 해당 파일 `sample_cohort` 전수 검색에서 다른 mock은 발견되지 않았습니다.
- `tests/auto_trade/infra/test_passive_measurement_store.py`: 미생성·아직 보이지 않는 root·다른 원본·정상 root·UTC/+09:00 동치·legacy missing/root-present를 원래 deadline에서 대조합니다.
- `tests/auto_trade/infra/test_effect_store.py`: 승인 트랜잭션의 1/2/5번째 쓰기 후 rollback, 원본·동일 시각 offset retry의 전체 SQL dump 불변, 변경 spec 충돌, 원래 deadline, post-COMMIT seal 누락·늦은 실제 가시성, NULL/text/Infinity/역전 시계, 공유 typed codec의 duplicate/nonfinite/untyped JSON 거절, legacy fact의 missing expectation과 backfill 거절을 검증합니다.

QA 시작 직전 테스트 내용을 `enrollment_qa_20260911_baseline.json`에 보존했고, 이 작업만의 최종 diff는 `enrollment_qa_20260911_changes_final.patch`입니다. 기존 dirty 변경 전체를 QA 수정으로 계산하지 않았습니다. `changes.patch`/`verification.json`은 token 보완 전 중간 증거로 보존합니다.

## 의미와 검증 경계

- 기존 REFUTE와 같은 합성 경로: 성공한 실제 측정 7개 → 승인된 maker 후보의 `open` OSError → 실제 비용 소비자가 성공 7개만으로 비교하지 못합니다. 정상 pending birth 대조군도 같은 분모 8개 중 unknown 1개를 유지합니다.
- 원래 deadline 직전에는 새 후보가 아직 성숙 표본에 포함되지 않고, 정확한 deadline에 누락이 드러납니다. EffectStore와 measurement store를 모두 새 인스턴스로 열어 재시작 시 메모리 목록에 의존하지 않음을 확인합니다.
- prepare→birth 중단은 claim 이전의 READY 상태입니다. 현행 `EntryExecutionPipeline._process_intent`는 이 상태를 재승인·재claim하지 않고 보류합니다. 테스트는 그 기존 정책과 0체결을 보존하며, 새 호가로 spec/birth를 재생성하면 실패합니다. 이 반례를 체결 복구로 허위 기술하지 않습니다. 별도 기존 birth-failure 테스트와 legacy-context 테스트가 실제 체결과 보호 수량의 일치를 확인합니다.
- 확정된 미래 가시성은 과거 expectation에서 제외합니다. 미봉인/손상/역전된 가시성은 빈 정상 cohort가 아니라 unavailable입니다. 뒤늦은 seal도 과거를 소급해 채우지 않습니다.
- UTC와 +09:00의 동일 instant는 첫 canonical bytes 및 전체 SQL dump를 바꾸지 않습니다. 원래 deadline/fee/book identity 변경은 충돌합니다.
- order의 cost-context token은 정확히 하나이고 spec.context_key의 SHA256과 일치해야 합니다. wrong-context와 duplicate-token 반례는 전체 SQL dump가 최초 상태와 동일하고 예약·승인·outbox가 모두 0임을 확인합니다. 정상 token 대조군은 원래 cohort expectation을 생성합니다.
- 제품 코드 수정 없이 테스트만 작성했습니다. Lead의 병행 소스 변경은 초기 baseline과 최종본 사이에 존재하며, 이를 QA 부작용이나 전체 세션 불변으로 주장하지 않습니다.

## 실행 증거

```powershell
.venv/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/enrollment_qa_20260911_run.py r4
# 29 passed, 237 deselected in 6.52s; exit 0
.venv/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/enrollment_qa_20260911_run.py compat3
# 5 passed, 258 deselected in 2.45s; exit 0
```

각 JSON에 실제 pytest 인자·전체 Python stdout/stderr·소스 경로별 SHA256 전후·테스트 해시·TEMP SQLite 대상 경로를 보존했습니다. 감사 hook은 TEMP 밖 SQLite 연결을 즉시 거절합니다. r3에서 32개, compat3에서 9개 실제 SQLite 대상이 모두 전용 OS TEMP 아래였습니다. 운영 파일의 동시 변화가 없었다는 주장은 하지 않습니다.

`git diff --check -- <세 테스트 파일>` exit 0; 세 파일 AST parse 성공. Git의 LF→CRLF 안내는 원문 그대로 verification JSON에 있습니다. 전체 엔진 회귀는 이 QA 역할에서 중복 실행하지 않았습니다.

## 실패와 재검증 이력

- r1: 14 passed / 4 failed. 두 건은 readonly 생성자에 `initialize=False` 누락, 한 건은 READY-before-claim 재시작을 즉시 체결로 잘못 기대한 fixture, 한 건은 `_intent()`의 AGGRESSIVE_REQUIRED가 비용 함수를 건너뛰는 사실을 누락한 fixture입니다. 전체 traceback을 r1 JSON에 보존했습니다. 제품 결함으로 승격하지 않았습니다. 레거시 비용 경로는 ADAPTIVE로 명시하고 payload digest를 재계산해 실제 경로에 도달시켰습니다.
- r2: 초기 계약의 신규 18개 통과. 이후 lead의 공유 codec 및 future visibility 계약 보완을 반영하여 r3의 26개로 확장했습니다.
- compat1: 기존 mock 두 곳의 5개 통과. 소스 보완 후 compat2도 5개 통과/exit 0였으나 pytest summary의 Hypothesis→Python platform WMI 호출에서 native `0x8007000e` 진단이 출력됐습니다. 전체 native stack을 `enrollment_qa_20260911_compat2_native_stderr.txt`에 도구 원출력에서 보존했습니다. 제품 assertion 실패로 분류하지 않았습니다.
- compat3: 동일 선택을 다시 실행하여 5개 통과/exit 0, native 진단 재발 없음. 외부 stderr까지 포함한 전체 프로세스 출력은 `enrollment_qa_20260911_compat3_process.txt`입니다. 플랫폼 문제의 일반적 해결을 주장하지 않습니다.
- r4: 마지막 token-binding 소스 보완 후 3개 직접 API 반례/대조군을 추가하여 신규 29개 통과. 전체 native 출력은 `enrollment_qa_20260911_r4_process.txt`, 최종 해시·diff 검사·변경 파일 집계는 `enrollment_qa_20260911_verification_final.json`입니다.

추가 S0/S1 제품 결함은 이 검증 범위에서 확인되지 않았습니다. 전체 엔진 검수·통합 판단은 lead가 소유합니다.
