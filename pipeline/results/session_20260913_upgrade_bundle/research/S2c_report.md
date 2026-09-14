# S2c — LadderPolicy materializer 주입

구현 반영, 커밋 없음. S2c 신규 케이스는 통과했으나 지정 테스트 묶음 전체 통과는 아님: 기존 FVG 테스트의 속성 접근 오류가 남아 있다. 확인 시각: 2026-09-14T09:13:25.9715628+09:00. 작업 기준 HEAD: `f449ab19`.

[산식 — 06과 같은 개선폭·불리한 끝]

- `00_auto_trade/src/auto_trade/risk/management.py:361`: LONG은 `min(ladder_entry_near_edge, position.entry_price)`, SHORT은 `max(...)`로 경제 기준가를 정한다. `:369`의 개선폭은 `abs(economic_reference - adverse_entry)`. `:370`의 방향 검사와 `:374`의 `improvement <= round_trip_cost_fraction * adverse_entry`가 기존 거부 조건이다. 이 파일은 수정하지 않았다.
- `00_auto_trade/src/auto_trade/scenario/geometry_primitives/ladder.py:332`: 같은 min/max와 개선폭 산식을 사용한다(`:345`, `:346`). 계획 단계에는 실체결가가 없으므로 LEG1의 `band.reference`를 사용한다. ADD의 불리한 끝은 LONG `band.high`, SHORT `band.low`다.
- **계획 하한과 06 재판정 하한은 구분한다.** 승인 브리프대로 계획 필요 개선폭은 `policy.min_rung_improvement_fraction * economic_reference`(`ladder.py:336`)이고, 정책 분수는 왕복 비용의 1.5배다. 06은 계속 실제 ADD 불리한 가격에 현재 왕복 비용을 곱한다. 두 하한의 가격 분모까지 동일하다고 주장하지 않는다. 신규 방향별 테스트는 계획 하한과 기존 06 비용 하한을 모두 확인한다.
- `00_auto_trade/src/auto_trade/app/bootstrap.py:1305`에서 기존 비용 해석 호출을 변수로 추출하여 manage와 scan이 재사용한다. `:1432`에서 `LadderPolicy(cost * 1.5)`를 주입한다. 안전계수에는 `# unverified initial`을 붙였으며 비용 해석 호출을 추가하지 않았다.

[변경 파일:함수]

| 파일 | 변경 |
| --- | --- |
| `00_auto_trade/src/auto_trade/scenario/geometry_primitives/ladder.py` | frozen `LadderPolicy`, `DEFAULT_LADDER_POLICY = LadderPolicy(0.0)`, `apply_ladder_economics` 추가. 기존 구조 rung 생성 함수는 유지. |
| `00_auto_trade/src/auto_trade/scenario/materializer.py:506` | 정책 kwarg·타입 검사. 구조 스탑 후처리 다음에 경제성 후처리(`:641`), 변경 후보의 선언·기하 재검사. |
| `00_auto_trade/src/auto_trade/app/scan.py` | `ScanPipeline.__init__` 정책 수신·타입 검사·저장, `_judge_frame`에서 materializer로 전달(`:1848`). |
| `00_auto_trade/src/auto_trade/app/bootstrap.py:780` | `build_runtime`에서 기존 비용 결과 재사용·정책 조립. |
| `tests/auto_trade/scenario/test_materializer.py:242` | LONG/SHORT × 0.3%/0.25% 갭, 깊이·경계·강등·digest 확인. `:317`에서 0.0의 직렬화 byte 동일성과 NONE의 객체 동일성 확인. |
| `tests/auto_trade/app/test_composition.py:50` | 실제 `ScanPipeline._judge_frame`의 정책 전달 및 잘못된 정책 타입 거부 확인. 소스·저장소·네트워크 대신 테스트 입력만 사용. |

Digest는 기존 구조 스탑 후처리와 같은 최종 바인딩을 따른다. `materializer.py:286`의 `bound_geometry`에 레그 역할·밴드·배분이 들어가며, 후처리 뒤 `:676`에서 이를 해시한다. 레그 재배치·제거 시 `input_digest`와 `scenario_id`가 달라짐을 테스트로 확인했다. 0.0은 후처리를 생략한 기존 경로와 직렬화 결과가 동일하다.

[강등 조건]

개선폭이 계획 하한보다 작으면 밴드 반폭을 유지하고 중심을 `기준가 ± (필요 개선폭 + half_width)`로 이동한다. 부동소수점 차감 때문에 하한에 조금 못 미치는 경우를 막도록 불리한 끝을 `math.nextafter` 한 칸 더 깊게 둔다.

LONG은 `boundary + 0.15 * gap < band.low`, SHORT은 `band.high < boundary - 0.15 * gap`을 엄격하게 지킨다. 경계 여유는 기존 `LadderConfig.boundary_margin_frac` 기본값을 읽는다. 양수·유한성·밴드 순서·진입가 쪽 여유를 만족하지 못하면 ADD를 제거한다(`ladder.py:361`).

강등 시 LEG1의 기존 `allocation_frac`는 유지하고 예비분을 `1 - LEG1 allocation_frac`로 둔다. 무기의 원래 단일 진입 배분을 역추정해 LEG1을 증액하지 않는다. 기존 fallback과 같은 `ladder_geometry_unavailable:` 접두사 뒤에 `ladder_economics_under_fee_floor`를 기록한다(`:375`). `second_entry` 선언은 유지하며, `NONE`과 정책 0.0은 원본 후보 객체를 반환한다.

갭 0.3%, 왕복 비용 0.12%에서는 양 방향 모두 깊어진 rung이 계획 하한과 06 비용 하한을 넘는다. 갭 0.25%에서는 같은 폭을 유지한 rung이 경계 여유에 들어가지 못해 단일 레그가 된다.

[테스트 명령 + 요약 줄 원문]

지정 묶음 1회:

```powershell
& 'C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe' -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/scenario/test_materializer.py tests/auto_trade/scenario/test_structural_stop_gate.py tests/auto_trade/app/test_composition.py tests/auto_trade/manage/test_adds.py --basetemp=C:/pt/wt_s2/.pt3
```

```text
5 failed, 196 passed in 3.50s
```

신규 네 실패는 테스트 픽스처 문제였다: LONG은 무기와 다른 `second_entry` 선언, SHORT은 변경한 진입 좌표와 기존 저항 좌표 사이의 불일치였다. 선언을 유지하고 테스트 레벨 좌표를 진입·스탑과 맞춘 뒤 실패한 신규 테스트만 재실행했다. 운영 코드는 이 과정에서 바꾸지 않았다.

```powershell
& 'C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe' -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/scenario/test_materializer.py::test_runtime_ladder_policy_deepens_or_honestly_downgrades --basetemp=C:/pt/wt_s2/.pt3
```

```text
4 passed in 1.54s
```

남은 실패: `test_a_construction_bound_dial_rebuilds_the_blueprint`. 이번에 수정하지 않은 기존 테스트 본문이 `FVGReclaimDayBlueprint.ladder_add_wait_seconds`를 읽다 실패한다. 별도 Python 프로세스에서 `git show HEAD:tests/auto_trade/app/test_composition.py`의 원문을 메모리에 로드하고 해당 기존 함수를 직접 호출해 재현했다. 무기 파일을 읽거나 수정하지 않았다.

```text
File "HEAD:tests/auto_trade/app/test_composition.py", line 336, in test_a_construction_bound_dial_rebuilds_the_blueprint
AttributeError: 'FVGReclaimDayBlueprint' object has no attribute 'ladder_add_wait_seconds'
```

뮤테이션 검증은 별도 Python 프로세스에서 `scan.py` 소스의 `ladder_policy=self._ladder_policy` 전달 한 줄만 메모리에서 제거하고 컴파일한 뒤 다음 노드를 실행했다. 디스크 파일은 변경하지 않았다.

```text
pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/app/test_composition.py::test_scan_passes_the_injected_ladder_policy_to_materializer --basetemp=C:/pt/wt_s2/.pt3
1 failed in 1.10s
```

실패 근거: 전달값이 `LadderPolicy(0.0018)` 대신 기본 `LadderPolicy(0.0)`이 되어 `assert received == [policy]`가 실패했다. 원본 배선에서는 지정 묶음 실행 때 통과했다. 전체 스위트는 실행하지 않았다.

[safety 출력]

```powershell
& 'C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe' scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade/app/scan.py 00_auto_trade/src/auto_trade/app/bootstrap.py
```

```text
safety invariant check: PASS
```

`git diff --check`: exit 0, 공백 오류 없음. Git의 LF→CRLF 안내는 출력됐다.

[남은 위험]

- 지정 테스트 묶음은 기존 FVG 속성 오류 때문에 전체 통과로 보고할 수 없다. 원인 추적·수정은 무기 파일 읽기/수정 금지 범위 밖이다.
- 안전계수 1.5는 승인된 미검증 초기값이다. 실체결가·현재 수수료·현재 스탑·08 발화 조건에 대한 06의 재판정은 계속 필요하다. 실제 ADD 발화나 수익 개선은 이번 단위 검증으로 확인하지 않았다.
- 후처리는 기본 구조 경계 여유 0.15를 사용한다. 비기본 무기별 `LadderConfig` 설정의 전수 대조는 지정 파일만 읽는 범위에서 수행하지 않았다.
- 런타임 시작·재기동·07 실행·킬스위치·risk 변경·새 env·의존성 변경·커밋은 수행하지 않았다.
- 테스트 임시 경로 `C:/pt/wt_s2/.pt3`는 남아 있다. 절대 경로와 디렉터리 속성을 확인한 뒤 별도 호출로 `Remove-Item -LiteralPath 'C:/pt/wt_s2/.pt3' -Recurse -Force`를 요청했으나 도구 실행 정책이 `blocked by policy`로 거부했다. 삭제를 우회하지 않았다.
