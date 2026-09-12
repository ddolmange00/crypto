# S12 공통 측정 → maker → 보호 기능 통합 검증

2026-09-11. 승인된 테스트 구현을 완료했다. **엔진 소스 수정 없이 기존 `tests/auto_trade/app/test_entry_execution.py:3587`에 신규 테스트 1개를 추가했고, 최종 신규 node 1 passed 및 관련 8개 파일 427 passed를 확인했다.** 신규 node는 427개에 포함되므로 합산하지 않는다. S11은 별도 lead 작업이며 이 변경의 소유 범위에 포함하지 않는다.

## 구현과 실제 도달

`test_chronological_collector_measurements_select_maker_and_protect_partial_fill`은 8개의 독립적인 임시 execution fixture와 하나의 공통 `SqlitePassiveMeasurementStore`를 사용한다. 각 창은 130초 간격이며 MODEL 측정 지평은 기존 120초다. 모든 clock/book/evidence/portfolio 시각과 scenario/intent ID를 창별로 설정하고 기존 scenario handoff로 READY를 만든다.

- 처음 7개 진입은 실제 sizing → 비용 resolver → 최종 Risk → prepare → 공통 측정 birth → taker 체결을 통과한다. sample/spec/completed row를 직접 주입하지 않는다.
- 실제 `PassiveTapeCollector`가 각 승인 ID의 tape를 읽어 MODEL full fill을 계산해도 원 지평까지 pending으로 남는다. 완료는 horizon+1초에 기록하며, 저장 **후** 과거 horizon을 조회하면 미래 완료 sample은 제외되고 당시 missing 멤버는 유지된다.
- 7번째 완료 뒤 공통 저장소를 닫았다 다시 열어 distinct7개 sample을 확인한다. 다음 진입은 같은 store를 조회해 실제 수량 가중 통계·비용 비교로 ADAPTIVE maker를 선택한다. floor·요율·판정 함수·Risk를 변경하거나 mock하지 않는다.
- maker 수락은 durable limit/NEW/예약/READY를 남긴다. 같은 collector가 working order와 MODEL observer 각각의 cursor로 동일 원 tape를 읽고, entry가 부분/전체 경제 체결과 보호를 같은 tick에 기록한다.
- 실제 STOP의 종류·수량·승인 stop 가격·NEW·동일 tick, 최종 STOP 교체 후 이전 세대 CANCELED·동일 tick을 검사한다. maker fee/역할/누적수량·잔여 예약·최종 consumed·READY 제거·재호출 중복0도 검사한다. 8번째 MODEL root는 원 지평 전이므로 경제 체결 완료 뒤에도 pending이다.

기존 파일 내용은 신규 함수 삽입분을 제거하면 작업 전 텍스트와 일치한다. 기존 사용자 변경은 보존했다. [변경 patch](test_entry_execution.change.patch), [원본 보존](test_entry_execution.before.py), [검사 결과](change_validation.json)에 근거가 있다. AST assertion 77개는 문장 수일 뿐 테스트 케이스 수가 아니다.

## 실행 증거

기존 `.venv-win/Scripts/python.exe`만 사용했다. 명령은 각 JSON의 `command`에 전체 argv로, OS 임시 basetemp·시작/종료 UTC·exit code·653개 엔진/테스트 파일 전후 SHA-256 및 변경 목록은 같은 JSON에 보존했다. pytest cache와 bytecode 쓰기를 끄고 임시 디렉터리는 실행마다 새로 생성했다.

| 실행 | 결과 | JUnit 소요초 | 증거 |
|---|---:|---:|---|
| 최초 신규 node | 1 passed, 실패/오류/skip0 | 3.542 | [명령·해시](node01.json), [JUnit](node01.xml), [log](node01.log) |
| 최초 관련 회귀 | 427 passed, 실패/오류/skip0 | 61.010 | [명령·해시](related01.json), [JUnit](related01.xml), [log](related01.log) |
| 검수 보강 후 신규 node | 1 passed, 실패/오류/skip0 | 3.290 | [명령·해시](node02.json), [JUnit](node02.xml), [log](node02.log) |
| **최종 관련 회귀** | **427 passed, 실패/오류/skip0** | **36.325** | [명령·해시](related02.json), [JUnit](related02.xml), [log](related02.log) |

최종 pytest 콘솔 시간은36.68초이며 위 값은 XML의 testsuite 시간이다. 실제 실행한 runner 명령:

```powershell
.venv-win/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_exposure/run_checks.py node01 node
.venv-win/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_exposure/run_checks.py related01 related
.venv-win/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_exposure/run_checks.py node02 node
.venv-win/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_exposure/run_checks.py related02 related
```

관련 회귀 파일은 `app/test_entry_execution.py`, `app/test_entry_service.py`, `app/test_passive_tape.py`, `app/test_passive_entry_lifecycle.py`, `infra/test_passive_measurement_store.py`, `execute/test_passive_measurement.py`, `learn/test_effective_n.py`, `entry/test_execution_policy.py` (모두 `tests/auto_trade/` 아래)다. 새 replay와 전체 엔진 회귀는 실행하지 않았다. `git diff --check -- tests/auto_trade/app/test_entry_execution.py`는 exit0이며 Windows LF/CRLF 안내만 있었다.

**동시 변경 한계:** node01은653파일 전후 변경0이다. 이후 실행들은 병행 S11 수정과 겹쳤다. related01에서 `app/scan.py`, `observe/builder.py`, `observe/cascade.py`, `observe/conditions.py`, `observe/models.py`; node02에서 `tests/auto_trade/observe/test_capture.py`; related02에서 `infra/observation_snapshots.py`, `tests/auto_trade/infra/test_observation_snapshots.py`, `tests/auto_trade/observe/test_cascade.py`가 변경됐다(소스 축약 경로는 `00_auto_trade/src/auto_trade/` 아래). **전체 current tree가 동결된 회귀라고 주장하지 않는다.** 대상 신규 테스트 파일은 각 실행 중 변경되지 않았으며 원 전후 해시는 모두 보존했다. 단순히 source가 이동했다는 이유로 S11을 중단하거나 반복 실행하지 않았다.

## 임시 원장 대조·독립 검수

완료된 node01/node02의 **pytest 임시 DB만** 표준 라이브러리 read-only URI + query_only로 읽었다. [추출기](read_test_evidence.py), [최종 node 원장 결과](node02_ledger_evidence.json)에 실제 SELECT와 DB/기존 sidecar 전후 동일 해시를 보존했다. 원장 원문은 각 실행 JSON에 기록한 OS 임시 경로에 남아 있다.

```powershell
.venv-win/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_exposure/read_test_evidence.py node01
.venv-win/Scripts/python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/s12_exposure/read_test_evidence.py node02
```

앞선7창은 각 market15/taker15, 마지막 창은 limit15 및 maker7.5+7.5를 기록했다. 공통 MODEL 원장은 root8개 중 completed7/pending1이며, 여러 pending revision을 독립 표본으로 계산하지 않았다. 이 수치는 synthetic fixture의 도달 증거다.

기본 상속 모델 Ampere가 읽기 전용으로 독립 맥락 검수를 수행했다. 초기 assertion 보강 제안2건을 모두 채택했고, 재검수에서 두 항목 해소·추가 중요 공백 없음으로 확인했다. [검수 기록](review.md). 검수자는 테스트를 별도 실행하지 않았으며 모델 계열 독립성이나 Sol/Terra 사용을 주장하지 않는다.

## 한계와 남은 S12

이 테스트는 **synthetic MODEL 기능 계약**이다. execution fixture별 fresh portfolio이므로 연속 계좌·공유자본 실험도, 자연 historical policy exposure도, 수익·추정 정밀도·7 KST paired day의 증거도 아니다. 기존 동결 tail의 root1/arm·maker0·INCONCLUSIVE 판정은 그대로다. source 결함은 발견하지 못했으며 source 수정은 수행하지 않았다. 설치·네트워크·운영 DB·봇·수집기 가동·새 replay는 수행하지 않았다.
