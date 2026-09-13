# S2b 판정 보고

- 기준: `C:/pt/wt_s2`, HEAD `82697e2c`(S2′). 기록 시각 실측: `2026-09-14T08:56:19.1261433+09:00`.
- 요청: “2차진입 rung 이 수수료 하한에 막히는가 + charter 저장 누락”. 지정 파일만 조사. 운영 코드 변경·커밋 없음.

## [판정1: 도달 가능/불가 + 산식 근거]

**불가 — 브리프의 갭 0.3%·왕복 비용 0.12% 조건에서 기본 rung의 불리한 밴드 끝은 비용 하한 미달.** 실제 운영 요율·차단 빈도는 미확인이다.

`scenario/geometry_primitives/ladder.py:197 add_rung_band`는 LONG의 `entry_band.low`, SHORT의 `entry_band.high`에서 무효화 경계까지의 갭만 사용한다. 기본 depth=0.50, half_width=0.12, boundary_margin=0.15(`:101-103`). 개선폭은 `(0.50 - 0.12) × gap = 0.38 × gap`이다. 이는 정확히는 **진입 밴드 끝→무효화 경계**의 갭이며, 승인 스톱 거리와 항상 같다는 주장은 하지 않는다.

`risk/management.py:93 _worst_fill_price`는 LONG=ADD high, SHORT=ADD low를 선택한다. `:324`의 경제기하에 이 가격과 ADD 밴드가 전달되고, `:357-375`는 `geometry.adverse_entry` 기준 개선폭이 `limits.round_trip_cost_fraction × adverse_entry` 이하이면 거절한다.

실제 `add_rung_band` 호출 측정(가정: 진입 끝 64,000, 갭 192, 비용률 0.0012; 운영 설정을 읽은 값이 아님):

| 방향 | 생성 ADD 밴드 | 개선폭 | 밴드 끝 기준 비용 하한 | 결과 |
|---|---|---:|---:|---|
| LONG | [63880.96, 63927.04] | 72.96 | 76.712448 | 미달 |
| SHORT | [64072.96, 64119.04] | 72.96 | 76.887552 | 미달 |

가격 좌표에 추가 지연 조정을 하기 전부터 미달한다. 실제 `solve_economic_geometry` 및 06 전체 승인 호출을 실행한 결과는 아니며, 저장된 실제 포지션의 도달성도 측정하지 않았다.

제안된 safety=1.5(`# unverified initial`)를 산식에만 대입하면 필요 개선폭=115.2, 필요 depth=`0.12 + 115.2/192 = 0.72`이다. 경계 조건은 `depth < 1 - 0.15 - 0.12 = 0.73`이므로 이 예시는 기하상 수용 가능하다. 갭/진입가격이 `0.0012×1.5/(1-0.15-2×0.12) = 0.0029508197` 이하이면 이 산식의 rung은 경계 조건을 만족하지 못한다. 코드에는 적용하지 않았다.

**seam 없음 — 06 사전 게이트가 유일 판정.** 확인 범위: `ladder.py`의 config·생성자·소비 함수, `materializer.py`의 비용 인자·blueprint 호출·기하 검사·정체성 바인딩, 지정 두 테스트 파일. Materializer는 `target_policy`를 받으며 `round_trip_cost_fraction`을 정체성에 묶지만(`:273`), `LadderConfig`로 비용을 주입하는 인자·대입은 이 범위에서 미발견이다. `:605-610`도 `target_policy`만 전달한다. 기존 `test_runtime_target_policy_is_bound_into_authoritative_candidate_identity`는 요율이 100배 달라도 rung 밴드가 같음을 검증한다.

따라서 요청의 “없으면 … 코드 변경 없이 판정만” 예외를 적용했다. 비용 충족 또는 단일 레그 강등을 보장하는 새 rung 테스트는 추가하지 않았다. 현재 구현이 그 두 결과 중 하나를 보장한다고 보고하지 않는다.

## [수정 파일:함수 또는 변경 없음]

- 운영 코드: **변경 없음**. rung·비용 게이트·스톱 기하·07 실행 경로 유지.
- `tests/auto_trade/scenario/test_materializer.py:240 test_birth_charter_policy_survives_durable_marker_round_trip`: 테스트 1개 추가.
- 본 보고서 1개 추가. 새 테스트 파일·전역/env 다이얼 없음.

## [판정2: 저장 여부 + 수정]

**저장됨 — 지정 범위에서 S1′ 세 값의 직렬화 누락 의심은 기각. 저장 코드 수정 없음.**

| 정책 값 | 출생 해석 및 JSON 저장 | 복원 |
|---|---|---|
| `breakeven_min_r` | `resolve_management_charter:523`에서 `spec.breakeven_min_r`를 `be_earn_r`에 보관, `charter_payload:636`에서 기존 키로 저장 | `deserialize_charter:826` 복원 후 `breakeven_min_r` property(`:309`)로 읽음 |
| `tp1_target` | resolver `:583`, v3 payload `:650`에서 `asdict(TargetSpec)` 저장 | `:804`, `:841-844`에서 TargetSpec/PriceBand 복원 |
| `runner_policy` | resolver `:584`, v3 payload `:651` | `:845`에서 복원 |

`CHARTER_VERSION=3`(`manage/charter.py:374`). `serialize_charter:656`의 정렬 JSON 전체가 `charter_digest:663`의 SHA-256 입력이다. `infra/effect_store.py:485-491`의 TEXT marker가 문서·digest를 그대로 보관하며, `_apply_position_marker:7858`의 COALESCE가 최초 쓰기를 보존한다. 조회는 `:6750-6751`, `:6888-6889`에서 해당 열을 반환하고, `app/manage_execution.py:6302-6304`는 `load_charter`로 읽는다.

추가 테스트는 명시적인 출생 spec을 resolver에 넣고, 실제 marker writer로 **임시 SQLite**에 저장한 뒤 연결을 닫고 새 연결로 복원한다. 세 값·BE 소비 값·JSON 바이트·digest가 유지되며, 동일 쓰기 반복과 다른 값의 덮어쓰기 시도에도 최초 값이 보존된다. charter 없는 행의 `load_charter(None)`과 book BE 폴백도 확인했다.

v1/v2 payload는 새 v3 키를 내보내지 않으며, reader는 기존 `be_earn_r`, `tp1_target=None`, `runner_policy=structure_trail`을 유지한다(코드 확인). 누락 키를 새로 추가하지 않았으므로 기존 digest/idempotency 형식을 변경하지 않았다. `manage/journal.py:1589-1591`의 희소 필드 방식도 확인했으나, 이미 저장되는 값을 중복 키로 추가할 이유가 없다.

## [테스트 명령 + 요약 줄 원문]

작업트리의 `.venv-win/Scripts/python.exe`는 존재하지 않았다. 설치 없이 확인된 `python`=`C:/Users/ddolm/AppData/Local/Programs/Python/Python312/python.exe`, pytest=`9.1.1`을 사용했다. 테스트 실행 셸에만 `PYTHONDONTWRITEBYTECODE=1`, `PYTHONPATH=C:/pt/wt_s2/00_auto_trade/src`를 설정했다.

실행 명령(실측 scratch 경로로 표시):

```powershell
python -m pytest -o addopts= -q tests/auto_trade/scenario/test_ladder_primitive.py tests/auto_trade/scenario/test_materializer.py -p no:cacheprovider --basetemp=C:/Users/ddolm/AppData/Local/Temp/s2b_2b302af0
```

요약 줄 원문, exit code 0:

```text
49 passed in 1.22s
```

추가 산식 검증은 `python -`에서 실제 `LadderConfig`·`add_rung_band`를 호출했다. 핵심 출력 원문:

```text
long: rung=(63880.96, 63927.04, 63904.0) near_improvement=72.96000000 fee_floor=76.71244800 under_floor=True
short: rung=(64072.96, 64119.04, 64096.0) near_improvement=72.96000000 fee_floor=76.88755200 under_floor=True
required_improvement=115.20000000 derived_depth=0.72000000 exclusive_max_depth=0.73000000 fits=True
min_gap_fraction_for_safety=0.0029508197
```

`git diff --check`: exit code 0, 공백 오류 없음(LF→CRLF 안내 경고만). 전체 스위트는 실행하지 않았다.

## [safety_invariant_check 출력]

미실행 — `risk/`·`app/*_execution.py` 변경 없음. 실행·리스크·관리 운영 코드 변경도 없음.

## [남은 위험]

- 기본 rung의 비용 미달은 해결되지 않았다. 기존 비용 주입 seam 부재 시 변경하지 말라는 지시에 따른 판정 결과다. 실제 운영 비용률과 T2 차단 빈도는 미확인이다.
- 테스트는 명시적인 spec부터 저장·복원까지 검증한다. `materializer.py:487-498 _build_management_charter`는 세 S1′ 값을 명시 인자로 전달하지 않는다. 실제 시나리오 정책이 출생 spec에 올바르게 공급되는지는 별도 확인이 필요하며, 이번 저장 왕복 통과가 그 배선을 증명하지 않는다.
- 실제 출생 fill의 marker 생성 호출부와 전체 실행 트랜잭션은 읽기 지정 범위 밖이므로 미확인이다. 임시 테이블의 실제 marker 함수 검증을 운영 재기동 검증으로 간주하지 않는다.
- 봇·collector·replay를 기동하지 않았고 운영 저장소를 수정하지 않았다. 커밋하지 않았다.
