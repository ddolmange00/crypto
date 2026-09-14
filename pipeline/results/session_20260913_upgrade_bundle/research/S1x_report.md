# S1x — A9 accepted 결함 4건 수정 결과

대표님 승인 브리프(2026-09-14)에 따라 `C:/pt/wt_s1`, HEAD `3aaed6ff`에서 작업했습니다. 커밋하지 않았습니다. 기존 테스트 파일에 finding별 테스트 함수 1개씩, 총 4개를 추가했습니다.

## #1 — 저장 경로의 진입 TP·BE 선언 소실

- [재확인 결과] 수정 전 실제 `SqliteScenarioStore.read_charter_spec()` 호출에서 TP 110·exit_frac 0.60이 `tp1_target=None`으로 복원됐습니다. 실패 출력의 spec은 `breakeven_min_r=1.0`, `runner_policy='structure_trail'`로 나타났습니다. `second_entry='BOTH'`는 기존 codec이 이미 보존했습니다.
- [수정 파일:함수] `00_auto_trade/src/auto_trade/infra/scenario_store.py:_charter_spec_payload`, `_charter_spec_from`. 기존 target codec을 재사용하여 TP·BE·runner 선언을 대칭 저장/복원합니다. `second_entry`의 기존 저장/복원을 유지합니다. 새 필드가 빠진 구 spec은 `(None, 1.0, 'structure_trail', 'NONE')` 기본값으로 복원되며, 기본값을 직렬화에서 생략해 구 spec payload bytes를 보존합니다.
- [소비자 확인] `app/entry_execution.py:3674`의 `_charter_markers()`가 reader 반환값을 `spec`에 받고, 3685의 `resolve_management_charter(spec, ...)`에 그대로 전달합니다. 소비자는 수정하지 않았습니다.
- [테스트 이름] `tests/auto_trade/infra/test_scenario_store.py::test_s1x_read_charter_spec_preserves_entry_declarations`
- [검증 결과] TP 110·exit_frac 0.60·BE 1.5·runner `trail_structure`·second entry `BOTH`의 실제 reader 왕복, 신규 candidate 왕복 bytes, 구 spec 기본값과 payload bytes를 확인했습니다.

## #2 — SECONDARY ADD의 second_entry=NONE 우회

- [재확인 결과] CONTINUATION·NONE, LONG 진입 97·현재가 98.4·R 거리 3, 확인봉·밴드 `[98, 98.6]`·목표 103·conviction 0.4로 실제 순수 관리 tick이 ADD intent를 생성했습니다. 현재 R은 `(98.4 - 97) / 3`으로 계산했습니다.
- [수정 파일:함수] `00_auto_trade/src/auto_trade/manage/secondary.py:secondary_permission`에서 charter의 `second_entry == 'NONE'`이면 permission을 반환하지 않습니다. `manage/service.py:run_manage_tick`은 해당 거부 사유를 기존 문자열 `second_entry_not_permitted`로 기록합니다.
- [경로 확인] `manage/adds.py:1080` 이후 LADDER/PYRAMID 선언 게이트는 이미 존재하여 수정하지 않았습니다. service의 SECONDARY permission 생산(1430), 선출된 ADD permission 선택(1821), 증강 ADD 조건(2033)은 모두 동일한 `secondary_add_leg`를 소비합니다. 생산 지점의 거부로 두 SECONDARY 조립 경로를 차단합니다.
- [테스트 이름] `tests/auto_trade/manage/test_secondary_fires_end_to_end.py::test_s1x_secondary_none_declaration_blocks_the_whole_tick`
- [검증 결과] NONE에서 ADD intent 없음·명시 사유·직접 permission 없음, 같은 입력을 `PULLBACK_ADD`로 바꾸면 ADD 생성됨을 확인했습니다. 기존 charter 없는 레거시 SECONDARY 테스트 계약은 유지했습니다.

## #3 — 부분익절 완료 러너의 유효 트레일 폐기

- [재확인 결과] LONG 100·R 5·TP 110·peak 4R·현재가 108·SL 100.2·잔량 0.4=보존 하한에서, 구조 트레일과 noise-floor가 모두 SL 104를 반환했습니다. 수정 전 관리 tick은 이를 `PARTIAL_EXIT`로 전환하여 TIGHTEN 검증에 실패했습니다.
- [수정 파일:함수] `00_auto_trade/src/auto_trade/manage/service.py:_tighten_stop_candidate`. peak 잠금선이 현재가를 넘었더라도 부분익절 예산이 소진됐으면 기존 구조 후보를 보존하여 동일한 noise-floor·rung·no-retreat 경로로 보냅니다. 소진 flag와 실제 잔량/보존 하한을 모두 확인합니다. 청산 예산이 남은 경우의 기존 PARTIAL 경로는 유지합니다.
- [선출 해제] `00_auto_trade/src/auto_trade/manage/priority.py:_PARTIAL_BUDGET_CAPPED_SITUATIONS`에 `EXHAUSTION_GIVEBACK` 한 줄을 추가했습니다. 브리프의 파일명 목록에는 없지만, 명시된 “EXHAUSTION PARTIAL을 소진된 익절 후보의 선출 해제 집합에도 포함” 지시를 적용하기 위해 해당 집합과 직접 소비 부분만 확인했습니다. 기존 해제 알고리즘은 변경하지 않았습니다.
- [테스트 이름] `tests/auto_trade/manage/test_service_soft.py::test_s1x_spent_runner_keeps_valid_trail_when_peak_lock_is_crossed`
- [검증 결과] 소진 flag가 True/False여도 잔량=보존 하한이면 `TIGHTEN_STOP`과 SL 104 directive를 확인했습니다. EXHAUSTION PARTIAL의 선출 해제도 같은 테스트 함수에서 확인했습니다.

## #4 — 캠페인 RR에 퇴역 정책 스톱 사용

- [재확인 결과] LONG 100·실제 스톱 99·TP 102·ADD 99.5·비중 25%·비교 risk_fraction 0.02에서 실제 스톱 99, 비교 스톱 98이며, 수정 전 `campaign_rr=1.1333333333333333`이었습니다. 기대값 `2.4285714285714284`와 달라 실패했습니다.
- [수정 파일:함수] `00_auto_trade/src/auto_trade/risk/economic_geometry.py:_baseline_comparison`, `solve_economic_geometry`, `BaselineComparison.as_payload`. 캠페인 RR을 실제 기하의 `adverse_entry` 및 `armed_stop`으로 별도 계산합니다. 기본 계획에서 `armed_stop`은 invalidation 좌표입니다. 퇴역 정책의 anchor/stop 계산과 비교 판정은 유지하고, 기존 비교 RR을 payload의 `retired_policy_campaign_rr`로 명시합니다.
- [테스트 이름] `tests/auto_trade/risk/test_engine.py::test_s1x_campaign_rr_uses_actual_stop_and_labels_retired_policy_comparison`
- [검증 결과] LONG/SHORT 대칭에서 실제 캠페인 RR `2.4285714285714284`, 퇴역 정책 비교값 `1.1333333333333333`을 확인했습니다. baseline 관측치 유무가 실행 기하 digest에 영향을 주지 않음도 확인했습니다. 승인 게이트는 수정하지 않았습니다.

## 테스트 명령 + 요약 줄 원문

실행 환경에는 `PYTHONDONTWRITEBYTECODE=1`을 설정했습니다. 수정 전에는 신규 회귀 4개만 실행했습니다.

```powershell
& 'C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe' -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/infra/test_scenario_store.py::test_s1x_read_charter_spec_preserves_entry_declarations tests/auto_trade/manage/test_secondary_fires_end_to_end.py::test_s1x_secondary_none_declaration_blocks_the_whole_tick tests/auto_trade/manage/test_service_soft.py::test_s1x_spent_runner_keeps_valid_trail_when_peak_lock_is_crossed tests/auto_trade/risk/test_engine.py::test_s1x_campaign_rr_uses_actual_stop_and_labels_retired_policy_comparison --basetemp=C:/pt/wt_s1/.pt4
```

종료 코드 1. 수집/fixture 오류 없이 각 결함의 기대 결과 assertion에서 실패했습니다.

```text
4 failed in 1.81s
```

수정 후에는 지정 테스트 묶음을 1회 실행했습니다. PowerShell에서 wildcard를 실제 파일 목록으로 확장했습니다.

```powershell
$s1xSecondaryTests = @(Get-ChildItem -Path 'tests/auto_trade/manage/test_secondary*.py' -File | ForEach-Object { $_.FullName })
$s1xEntryTests = @(Get-ChildItem -Path 'tests/auto_trade/app/test_entry_execution*.py' -File | ForEach-Object { $_.FullName })
& 'C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe' -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/infra/test_scenario_store.py tests/auto_trade/manage/test_adds.py tests/auto_trade/manage/test_service_soft.py @s1xSecondaryTests tests/auto_trade/risk/test_engine.py @s1xEntryTests --basetemp=C:/pt/wt_s1/.pt4
```

종료 코드 0. 신규 회귀 4개 포함.

```text
618 passed in 80.74s (0:01:20)
```

## safety 출력

```powershell
& 'C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe' scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade/infra/scenario_store.py 00_auto_trade/src/auto_trade/manage/secondary.py 00_auto_trade/src/auto_trade/manage/service.py 00_auto_trade/src/auto_trade/manage/priority.py 00_auto_trade/src/auto_trade/risk/economic_geometry.py
```

종료 코드 0.

```text
safety invariant check: PASS
```

`git diff --check`도 종료 코드 0, 오류 출력 없음입니다.

## 남은 위험 / 범위

- 과거 payload에서 이미 소실된 선언은 복구하지 않습니다. 새 필드가 없는 구 spec에는 기존 기본값을 적용합니다.
- 검증 범위는 지정 테스트 묶음과 변경 운영 파일의 안전 불변식 검사입니다. 전체 스위트·외부 모델 재검수·봇 재기동·운영 상태 검증은 실행하지 않았습니다.
- 새 액션 enum, 스톱 기하/노이즈 floor 값, 07 실행, 킬스위치, risk 승인 게이트는 수정하지 않았습니다.
- 수정 운영 파일 5개·기존 테스트 파일 4개이며, 새 작업 파일은 이 보고서 1개입니다. HEAD는 `3aaed6ff` 그대로이며 커밋하지 않았습니다.
- 지정 pytest 명령이 만든 `C:/pt/wt_s1/.pt4`는 미정리 상태입니다. 삭제 전 절대 경로와 일반 디렉터리 속성을 확인했으나, 자동 승인 검토가 `Remove-Item ... -Recurse -Force`를 `blocked by policy`로 거부했습니다. 다른 경로/수단으로 우회 삭제하지 않았습니다.
