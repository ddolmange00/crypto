# S1′ 구현 보고 — 검증 미완료

확인 시각: 2026-09-14T08:06:23.9190192+09:00 (`Get-Date -Format o`).

요청: “시나리오에 맞는 포지션관리 정책”, 지정 파일만 열람·최소 변경·커밋 금지.

코드와 기존 테스트에 정책을 반영했지만 완료 판정은 하지 않는다. 지정 테스트 묶음 1회에서 `6 failed, 322 passed`, 실패한 6개 재검증에서 `1 failed, 5 passed`였다. 같은 경계 케이스가 두 번 실패하여 추가 수정·재실행을 중단했다. 안전 검사는 PASS. 봇·저장소·실행 계층 변경, 재기동, 전체 스위트, 커밋은 하지 않았다.

## [BTC 사례 원인(코드 경로)]

대표님 제공 원장: `target_zone_reached / tighten_stop / accepted`, 이후 `exhaustion_giveback / tighten_stop / no_stop_candidate:floor_no_improvement`. 라이브 원장은 이번 작업에서 다시 읽지 않았다.

코드로 확인한 목표 미실현 경로:

1. `app/manage_execution.py:4305`는 `candidate.payoff.exit_policy`를 관리 프레임에 전달한다. 같은 파일 `:4329`는 `exit_policy is None`일 때만 `payoff.targets`에서 `take_profit_1`을 설정한다. ExitPolicy가 있는 경우 기존 TP1 경로는 활성화되지 않는다.
2. 수정 전 `manage/priority.py::_POLICY[TARGET_ZONE_REACHED]`는 기본 PARTIAL_EXIT에 `conviction_action=TIGHTEN_STOP`을 선언했다. `_resolve_once`가 대체 액션 허용 조건과 완화 하한을 통과하면 TIGHTEN_STOP으로 바꿨다. 따라서 제공 원장의 “목표 상황인데 tighten”은 계획 TP를 확신도 판단으로 대체할 수 있었던 이 분기와 연결된다. 당시 확신도·outlook의 개별 값은 미확인이다.
3. `manage/service.py::run_manage_tick`은 선출 액션이 TIGHTEN_STOP이면 스탑 후보만 조립했다. PARTIAL_EXIT를 선출했어도 기존 일반 부분익절 분기는 `tp1_scaleout_fraction`을 사용했으며, 진입 `TargetSpec.exit_frac`을 읽는 분기는 없었다. 즉 목표 도달 액션과 실현 비율 양쪽에 계획 TP 인계가 필요했다.
4. 수정 후 목표 정책은 대체 액션 없이 PARTIAL_EXIT(`priority.py:228`), 목표 비율은 출생 charter의 `tp1_target.exit_frac`(`service.py:1684`)이다. 양방향 테스트에서 0.60 실현·0.40 잔여를 확인했다.

스탑 floor 자체는 이번 원인 수정 대상이 아니다. 기존 S1의 peak 잠금선·잠금 불가 시 절반 실현과 스탑 기하는 보존했다.

## [규칙 1~5 → 변경 파일:함수]

| 규칙 | 변경 위치 | 반영 내용 |
|---|---|---|
| 1. 목표까지 기다린 뒤 계획 TP | `manage/priority.py::_POLICY`, `_resolve_once`; `manage/service.py::run_manage_tick` | TARGET_ZONE_REACHED의 tighten 대체안 제거. 같은 P3 부분익절 후보끼리는 계획 목표를 먼저 선출. charter 목표 좌표로 판단하고 그 exit_frac을 기존 ReduceDirective 경로에 전달. |
| 2. 목표 전 소액 부분익절 제한 | `manage/priority.py::_resolve_once` | 같은 틱의 목표 도달·THESIS_DISQUALIFIER_FIRED·STRUCTURAL_INVALIDATION·REVERSAL_EVIDENCE가 없으면 P3 기본 PARTIAL_EXIT 정책을 TIGHTEN_STOP으로 해석. 해당 틱 정책을 선출 순서와 완화 하한에 함께 사용하여 재현 입력을 유지. |
| 2. S1 반납 실현 범위 | `manage/service.py::run_manage_tick` | charter에 목표가 있으면 peak가 목표대에 도달했을 때만 S1 절반 실현을 허용. 목표 전 반납을 구분하는 근거는 출생 목표 좌표와 같은 R 단위의 peak다. 목표 실현 후 잔여 러너만이라는 완전한 조건은 아래 한계 참조. |
| 3. BE는 R 기준 | `scenario/models.py::ManagementCharterSpec`; `manage/charter.py::resolve_management_charter`, `effective_be_earn_r`; `manage/soft_facts.py::_classify_soft_facts`; `manage/payoff.py::PayoffConfig`, `breakeven_stop_outcome`; `manage/service.py::_tighten_stop_candidate`, `run_manage_tick` | `breakeven_min_r=1.0 # unverified initial` 선언. 출생 후 기존 durable `be_earn_r` 필드에 고정하고 `breakeven_min_r` property로 읽음. favorable_r가 선언 이상일 때만 BE 사실 발화. 봉 수가 None·0이어도 R을 충족하면 후보를 계산. 기존 시간 필드와 호출 시그니처는 호환용으로 유지하되 BE 조건에서는 제거. charter가 없을 때만 PayoffConfig의 새 필드를 읽음. |
| 4. 선언별 ADD | `manage/adds.py::_classify_add_facts`, `evaluate_add_situations`; `manage/service.py::run_manage_tick` | second_entry NONE이면 두 생산자 침묵. LADDER는 PULLBACK_ADD/BOTH, PYRAMID는 PYRAMID_ADD/BOTH만 허용. PYRAMID는 같은 틱 soft_facts의 TREND_ALIVE도 필요. 기존 무효화 blocking_fact_present·CANCEL_RESTING 경로 유지. |
| 5. 출생 불변 인계 | `scenario/models.py::ScenarioCandidate.__post_init__`, `ManagementCharterSpec`; `manage/charter.py::PositionManagementCharter`, `resolve_management_charter`, `charter_payload`, `deserialize_charter`, `validate_charter` | 후보의 실제 `payoff.targets[0]`·runner_policy를 spec에 묶고 charter v3로 저장·복원. 기존 v1/v2를 계속 읽음. 구조 트레일 러너 정책을 관리 후보 단계에서 읽음. |

새 액션 enum·전역/env 다이얼은 추가하지 않았다. `app/manage_execution.py`는 읽기만 했다. 기존 S1 수정 세 파일과 기존 `S1_report.md`를 보존했다. 요청된 이 보고서만 새 산출물로 작성했다.

S2′: 지정 파일 검색 범위에서 기존 second_entry 선언은 미발견이었다. `ManagementCharterSpec.second_entry` 문자열 필드 하나를 선언 seam으로 추가했다. 패밀리별 선택 생산자는 이번 허용 파일 범위에서 구현하지 않았으며 기본값은 NONE이다.

## [테스트 명령 + 요약 줄 원문]

Windows에서 wildcard를 명시 파일로 확장했다. 일치 파일은 `test_adds.py`, `test_priority_models.py`였다.

```powershell
C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q tests/auto_trade/manage/test_service_soft.py tests/auto_trade/manage/test_payoff.py tests/auto_trade/manage/test_stop_noise_floor.py tests/auto_trade/manage/test_adds.py tests/auto_trade/manage/test_priority_models.py --basetemp=C:/pt/wt_s1/.pt
```

```text
6 failed, 322 passed in 2.93s
```

새 정책 케이스: 목표에서 0.60/0.40·멱등키·러너 선출 해제, 목표 전 P3 단독 경고 제한·무효화 우선순위, BE의 시간 독립성과 선언 R 기준, second_entry 네 선언·TREND_ALIVE 누락·무효화 시 ADD 억제. 이 케이스들은 첫 실행에서 통과했다.

실패한 기존 케이스만 입력·기대값을 새 정책에 맞추어 갱신하고 재검증했다.

```powershell
C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q tests/auto_trade/manage/test_service_soft.py::test_breakeven_elect_falls_back_to_the_trail_when_the_be_producer_abstains tests/auto_trade/manage/test_adds.py::test_pyramid_has_no_r_distance_upper_cap_turtle_bounds_by_unit_count tests/auto_trade/manage/test_adds.py::test_retrace_band_declaration_equals_its_effective_reach_f4 tests/auto_trade/manage/test_adds.py::test_pyramid_retrace_at_exact_min_boundary_fires_float_safe tests/auto_trade/manage/test_adds.py::test_kkeutmul_defence_is_structural_after_the_r_cap_retired tests/auto_trade/manage/test_adds.py::test_s6_trigger_label_names_the_branch_that_actually_passed --basetemp=C:/pt/wt_s1/.pt
```

```text
1 failed, 5 passed in 2.33s
```

남은 실패는 `tests/auto_trade/manage/test_adds.py::test_retrace_band_declaration_equals_its_effective_reach_f4`다. 이 테스트의 새 cap 조회는 favorable_r를 전달하지 않는다. `manage/charter.py::_normalized_peak_r`는 두 R 입력 중 하나라도 None이면 None을 반환하므로, `effective_giveback_cap_r`는 peak별 cap 대신 출생 기본 cap 0.5를 반환한다. 실제 ADD 분류기는 두 입력을 모두 받아 peak별 cap을 사용하므로 테스트가 준비한 경계와 달라진다. 이 원인은 파일과 실패 출력으로 확인했다. 권장 후속 수정은 테스트의 cap 조회에 유효한 favorable_r를 함께 전달하여 실제 분류기와 같은 경계를 준비하는 것이다. 두 번째 실패 후 해당 수정·세 번째 실행은 하지 않았다.

출력 로그:

- `C:/Users/ddolm/AppData/Local/Temp/S1p_pytest_02bd21c5adab46179f8266bb7d6c9b8d.log`
- `C:/Users/ddolm/AppData/Local/Temp/S1p_retry_b397f68ff1674a7ca3bc1c33d7d547b0.log`

`git diff --check`: 오류 출력 없음. 변경 소스 7개 AST parse: `AST: 7 changed source files parsed`.

## [safety_invariant_check 출력]

```powershell
C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade/manage/adds.py 00_auto_trade/src/auto_trade/manage/charter.py 00_auto_trade/src/auto_trade/manage/payoff.py 00_auto_trade/src/auto_trade/manage/priority.py 00_auto_trade/src/auto_trade/manage/service.py 00_auto_trade/src/auto_trade/manage/soft_facts.py 00_auto_trade/src/auto_trade/scenario/models.py tests/auto_trade/manage/test_adds.py tests/auto_trade/manage/test_payoff.py tests/auto_trade/manage/test_priority_models.py tests/auto_trade/manage/test_service_soft.py
```

```text
safety invariant check: PASS
```

종료 코드 0. 로그: `C:/Users/ddolm/AppData/Local/Temp/S1p_safety_b5b8063869714669a3da915660a52416.log`.

외부 검수는 변경 diff만 stdin으로 전달하고 도구·세션 저장을 끈 Claude 호출을 시도했으나 `review exit: 1`, `Not logged in · Please run /login`으로 실행되지 않았다. 외부 finding·채택/기각 결과는 없다.

## [남은 위험]

1. 검증 미완료: 위 경계 테스트 한 개가 실패 상태다. 지정 묶음의 최종 전체 통과를 주장할 수 없다.
2. 기존 포지션 한계: v1/v2 charter에는 TargetSpec이 없다. 이 경우 목표 익절 비율은 기존 일반 부분익절 경로가 남는다. 라이브 BTC의 0.60 비율을 기존 durable charter까지 소급 복원한 것은 아니다. 새로운 spec→charter의 목표 비율 인계만 구현·단위 검증했다.
3. S1 범위 한계: 새 조건은 “peak가 목표에 도달함”을 증명하며 “계획 TP 체결 후 잔여 러너”를 별도로 증명하지 않는다. 목표 없는 기존 charter는 S1 조건을 유지한다. `service.py::_cap_partial_directive_to_runner_floor`가 잔여 하한을 보존하므로 계획 TP로 예산을 소진한 러너의 추가 절반 실현은 차단된다. 실행 계층·원장 변경 없이 이를 해소했다고 주장하지 않는다.
4. ADD 통합 한계: NONE·charter 부재·구버전 charter는 두 `adds.py` 생산자를 차단한다. S2′의 패밀리별 명시 선언이 필요하다. 별도 `SECONDARY_SIGNAL_SUPPORTS`/secondary ADD 경로는 이번 두 생산자 변경에 포함하지 않았으므로 모든 증량 경로의 second_entry 통합을 완료한 것은 아니다.
5. 무효화 동반 테스트의 의미: P3 PARTIAL을 허용할 증거는 생기지만 실제 같은 틱의 P1/P2 사실이 우선 선출되어 FULL_EXIT/EXIT_ONLY가 된다. 이를 PARTIAL로 강등하면 기존 안전 우선순위를 바꾸므로 요청의 “무효화 동반 → PARTIAL”을 최종 선출 액션으로 그대로 구현하지 않았다.
6. 출생 저장·복원 전체 파이프라인, 기존 포지션 마이그레이션, 패밀리별 선언 생산자 및 운영 적용은 미검증이다. 지정 파일 밖 소비자·직렬화 코드는 열람하지 않았고 봇 재기동도 하지 않았다. BE 기본 1.0R은 요청대로 미검증 초기값이다.

커밋 없음. 수정 파일은 worktree에 남겨 두었다.
