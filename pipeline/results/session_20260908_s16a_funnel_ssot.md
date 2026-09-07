---
type: session-result
status: completed
updated: 2026-09-08
tags: [crypto, v2-rebuild, s16a, desk-v2, decision-funnel]
branch: feature/v2-rebuild
base_head: 8cbb5476
---

# S16-a — 깔때기 축 통합 + `/api/funnel`

## 결과

`daily_self_review.py`의 9축 계산을 깔때기 SSOT로 노출하고, Desk의 중복 집계를 해당 함수 호출로 교체했다.
`GET /api/funnel`, `/api/trade`, `/api/briefing`은 모두 동일한 `desk_data.funnel_summary()` 결과를 소비한다.
UI는 오늘/전기간 9축을 직접 바인딩하며 단계 간 비율은 계산하지 않는다.

## 1. 변경 파일·요지

- `scripts/analysis/daily_self_review.py`: 9축 순서·라벨·단위, 두 시간창 계산, 체결/종결 공통 산술,
  축별 `valid_n`·`missing_n`·결측 표기를 SSOT로 노출했다. 기존 일일 자가복기 계산 경로는 같은 함수를 사용한다.
- `scripts/ops/desk_data.py`: 자체 scan/scenario/risk/fills 집계를 제거하고, 저장소 경로와 KST 오늘/전기간
  창만 만든 뒤 `daily_self_review.decision_funnel_window(s)`를 호출하도록 축소했다. 전기간 일 분모는 최초
  관측 KST 날짜부터 현재 KST 날짜까지의 달력일 수로 계산해 무거래일을 포함한다.
- `scripts/ops/crypto_desk.py`: `GET /api/funnel`을 추가하고 `/api/trade`·`/api/briefing`을 공통 `_funnel()`
  생산자에 유지했다.
- `scripts/ops/desk_ui.html`: 고정 5단 카드 대신 응답의 `axes` 9개를 렌더한다. 금지된 라벨과 단계 간 비율
  표기를 제거하고 KST 집계시각·KST 달력일 분모를 표시한다.
- `tests/test_crypto_desk.py`: 9축, 위젯 생산 키, 생산 페이로드 키 제거 mutation, KST 분모, 결측,
  ENTRY/ADD 및 완전종결/부분청산 분리, API·UI 공용 바인딩 계약을 추가했다.
- `tests/test_daily_self_review.py`: 기존 체결 산술에 `partially_closed_open_positions` 회귀 단언을 추가했다.

경계 준수: `00_auto_trade/**`, `data/**`, `config/**`, `.env`, 봇·`./ctl`은 수정·실행하지 않았고 git commit도
생성하지 않았다. 데스크 프로세스 재기동도 수행하지 않았다. 검증 중 워크트리에 나타난 병렬 작업의
`00_auto_trade/**` 변경은 사용자 자산으로 보존하고 읽기·수정·정리 대상에서 제외했다.

## 2. `/api/funnel` 응답 스키마

상위 키:

| 키 | 의미·단위 | 결측 표기 |
|---|---|---|
| `schema_version` | `decision_funnel.v2` | 고정 |
| `available`, `reason` | 한 축 이상 계측 가능 여부와 전체 사유 | 축별 사유 참조 |
| `as_of_kst`, `kst_day` | ISO-8601 `+09:00` 집계시각, KST 날짜 | 임의 UTC 표시 없음 |
| `axis_count`, `axis_order`, `axes` | 9, 고정 축 순서, 위젯 행 | 축 누락 금지 |
| `calendar_day_denominator` | 오늘 `1일`, 전기간 KST 달력일(무거래일 포함) | `all_time_display = "— / 계측 없음"`, `valid_n`, `missing_n` |
| `missing_display` | 공통 결측 문자열 | `— / 계측 없음` |
| `unit_note` | 축마다 단위가 달라 단계 간 비율을 산출하지 않는다는 계약 | 고정 |
| `today`, `all_time` | SSOT 원본 계산 결과 | 원장별 fail-soft 사유 포함 |

`axes[]`의 모든 원소는 `key`, `label`, `unit`, `today`, `all_time`을 갖는다. 각 시간창 셀은
`available`, `value`, `display`, `valid_n`, `missing_n`, `reason`을 항상 생산한다.

| 순서·키 | 표시 축 | 단위 |
|---:|---|---|
| 1 `opinion_firings` | 03 의견 발화 | 행 |
| 2 `materializations` | 04 시나리오 물질화 | 행 |
| 3 `unique_scenarios` | 고유 시나리오 | 시나리오 |
| 4 `entry_watch` | 05 leg 상태·watch 보류 | leg / 5초 틱 |
| 5 `risk_evaluations` | 06 평가 | 행 |
| 6 `unique_intents` | 고유 인텐트 | 인텐트 |
| 7 `redecisions` | 재판정 | 행 |
| 8 `fills` | 07 체결 ENTRY·ADD | 체결; `display = "ENTRY n · ADD n"` |
| 9 `closures` | 종결 상태 | 포지션; 완전 종결과 부분청산 후 열림 분리 |

생산 원장이나 필수 생산 키가 없으면 수치 `0`을 만들지 않고 `value = null`,
`display = "— / 계측 없음"`, `valid_n = 0`, 양수 `missing_n`, 구체적 `reason`을 반환한다. 생산자가 존재하고
실제 행이 없는 경우에만 측정된 `0`이다.

## 3. 제거한 중복 계산

- `scripts/ops/desk_data.py:1415-1478`(변경 전) `_funnel_scan` 제거 →
  `scripts/analysis/daily_self_review.py:1160-1361` `weapons_section` 재사용.
- `scripts/ops/desk_data.py:1481-1530`(변경 전) `_funnel_scenarios` 제거 →
  `scripts/analysis/daily_self_review.py:412` `scenario_leg_section` 재사용.
- `scripts/ops/desk_data.py:1533-1567`(변경 전) `_funnel_risk` 제거 →
  `scripts/analysis/daily_self_review.py:754` `risk_census_section` 재사용.
- `scripts/ops/desk_data.py:1570-1603`(변경 전) `_funnel_fills` 제거 →
  `scripts/analysis/daily_self_review.py:283` `_summarize_fill_rows`와 `:452` `funnel_fills_section` 재사용.
- 현재 Desk 어댑터는 `scripts/ops/desk_data.py:1452` `funnel_summary` 하나이며, 공통 창 계산은
  `scripts/analysis/daily_self_review.py:1749` `decision_funnel_window`와 `:1774`
  `decision_funnel_windows`가 소유한다.

## 4. 추가 테스트

- 응답 축 순서·개수와 모든 위젯 바인딩 키 존재 계약.
- 생산된 페이로드에서 `display` 키 하나를 제거하면 계약 테스트가 실패하는 mutation.
- 오늘/전기간 9축 실제 카운트와 전기간 KST 달력일 분모 5일(중간 무거래일 포함).
- scan 원장 부재 시 `— / 계측 없음`, `valid_n = 0`, 양수 `missing_n`, 다른 축 생존.
- ENTRY와 ADD 분리, 완전 종결과 부분청산 후 열린 포지션 분리.
- `/api/funnel` HTTP 계약 및 `/api/trade`·`/api/briefing` 공통 `_funnel()` 소비.
- UI 9축 동적 바인딩과 금지 문자열 부재.
- 기존 일일 자가복기의 부분청산 후 열림 산술 회귀.

## 5. 검증

실행 명령:

```powershell
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/test_crypto_desk.py tests/test_daily_self_review.py tests/test_desk_active_plans.py tests/test_desk_direction_axes.py
```

요약행:

```text
194 passed in 12.66s
```

추가 정적 검증: 변경 Python 파일 `py_compile` 통과, Ruff fatal 오류 선택(`E9,F63,F7,F82`) 통과,
`desk_ui.html`의 금지 문자열 검색 0건, `git diff --check` 오류 0건.

## 6. 미해결

- 코드·계약·지정 회귀 기준 미해결 0건.
- 운영 중 데스크는 지시대로 재기동하지 않았다. 변경된 Python을 라이브 프로세스에 반영하는 재기동은 lead가
  수행해야 한다. HTML은 다음 요청부터 디스크의 완성본을 읽는다.
- 동시 작업 상태: 착수 시 HEAD는 지시값 `8cbb5476`였으나 마감 확인 시 같은 브랜치 HEAD가 외부 병렬 작업으로
  `79e68e88`까지 전진했다. 이 세션은 commit/reset을 수행하지 않았으며 S16-a 변경은 미커밋 상태다.

## 7. Claude opus REFUTE 검수 반영

판정 `S0 0 · apply-with-fixes`의 필수 S2와 권장 S3를 다음과 같이 처리했다.

| 항목 | 판정 | 반영 내용 |
|---:|---|---|
| 1 | 반영 | funnel SSOT의 `today`/`all_time`에 `scan.abstain_top`을 추가하고, 오늘 진입 0건 설명이 이 03 발화 기권 사유를 직접 읽게 재배선했다. 06 deny가 없어도 원인 집계가 사라지지 않는다. |
| 2 | 반영 | `/api/replay/compare`의 `scan_candidates` 라벨을 `조건 발생`으로 변경했다. HTTP 응답 전체 JSON에 금지어 `후보`가 없는지 검증한다. |
| 3 | 반영 | `LegState` 열거형에서 상태 목록을 직접 만들고 전체 상태를 계상한다. 미정의·손상 상태는 `missing_n`과 `unknown_states`로 드러낸다. `approved`·`working`·`filled`만 있는 회귀 테스트를 추가했다. |
| 4 | 반영 | 오늘 창은 5초 캐시와 경량 집계를 유지하고, 전기간 창은 60초 별도 캐시와 상세 JSON 진단 집계를 사용한다. 캐시 producer는 `_READER_LOCK` 밖에서 계산하고 결과 대입만 별도 캐시 락으로 보호한다. TTL 분리와 잠금 비점유를 테스트했다. |
| 5 | 반영 | 소비 응답을 변조하던 테스트를 생산자 `DECISION_FUNNEL_AXES` 축 정의 제거 mutation으로 교체했다. 축 하나가 빠지면 응답 계약 검증이 실패한다. |
| 6 | 반영 | `funnelCard`의 죽은 `denyTop`·`denyTopAll` 인자와 미사용 `.funnel .st.sub2` CSS를 제거했다. `막는 제약 상위 사유`는 기존 리스크 패널이 소유한다. |
| 7 | 반영 | `crypto_desk._funnel()`이 공통 `_section()`을 재사용하게 단순화했다. |
| 8 | 반영 | 구조화 축 값에 명시적 `display`가 없으면 예외로 계약 위반을 드러낸다. 손상 진단 JSON은 해당 행·필드만 결측 처리하고 `_query`도 `ValueError`를 fail-soft 처리한다. watch DB는 reader와 같은 `CRYPTO_V3_WATCH_DISPOSITIONS_DB` override를 따른다. |
| 9 | 미반영(의도적) | KST 자정을 걸친 run을 `last_event_time >= start AND first_event_time < end`로 전량 포함하는 술어는 S01 검수 S3와 같은 알려진 한계다. 이번 슬라이스에서는 동작을 바꾸지 않았고 별도 설계·수정 대상으로 남긴다. |

변경 범위는 `scripts/analysis/daily_self_review.py`, `scripts/ops/desk_data.py`,
`scripts/ops/crypto_desk.py`, `scripts/ops/desk_ui.html`, `tests/test_crypto_desk.py`,
`tests/test_daily_self_review.py`, 이 세션 결과 파일로 제한했다. `desk_ui.html`은 교정 완성본을 한 번에 저장했다.
`00_auto_trade/**`와 `tests/auto_trade/**`를 포함한 S03 변경은 읽기·수정·정리 대상에서 제외했다.

검수 반영 후 지정 회귀 명령의 최종 요약행:

```text
201 passed in 13.61s
```

추가 검증은 변경 Python 파일 `py_compile`, Ruff fatal 오류 선택(`E9,F63,F7,F82`),
`desk_ui.html` 금지 문자열·죽은 바인딩 검색, 허용 파일 대상 `git diff --check`를 통과했다.
commit과 데스크 재기동은 수행하지 않았다.
