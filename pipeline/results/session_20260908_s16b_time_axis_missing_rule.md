---
type: session-result
status: completed
updated: 2026-09-08
tags: [crypto, v2-rebuild, s16b, desk-v2, time-axis, missingness]
branch: feature/v2-rebuild
base_head: 2111936b
---

# S16-b — 시간 축 + 결측 규칙 전면 적용

## 결과

Desk 표시 시각을 KST 한 축으로 통일하고, 미국 발표·세션에는 서버가 계산한
America/New_York 현지시각과 EST/EDT·DST 적용 여부를 병기했다. 표시값의 결측은
`— / 계측 없음`으로 표시한다. 일별 성과는 첫 원장일 이후의 무거래일만 0건·0손익의
**관측된 0**으로 채우고, 첫 원장일 이전 날짜는 결측으로 보존한다. `미생산` 위젯 표시는
생산자 골격이 생기는 S16-e에서 적용한다.

## 1. 변경 파일·요지

- `scripts/ops/desk_data.py`
  - S02 시간 SSOT `auto_trade.observe.us_session`의 `KST`, `kst_calendar_day`,
    `kst_day_bounds`, `to_new_york`를 import해 재사용한다.
  - `_desk_time_axis`를 추가해 KST 표시, ET 표시, EST/EDT, DST 적용 여부와 감사용 UTC 원문을
    한 응답 계약으로 생산한다.
  - 경제 캘린더·발표 관측·미장·뉴스 payload에 시간축을 배선하고, 최근 06/gate/manage 행의
    잘린 시각을 완전한 timezone-aware UTC ISO instant로 교체했다.
  - Yahoo 현물·선물의 최종 체결 원천시각을 행별로 보존해 조회시각과 분리했다.
  - `kst_calendar_performance_days`와 `kst_calendar_pnl_days`로 무거래일을 포함하는 KST 일별
    연속열과 분모 메타데이터를 생산한다. 성과 행이 없는 첫 원장일 이전은 `None`과
    `observed_zero=False`로 보존한다.
  - 표시·산술·정렬의 결측 0 대입을 제거하고 `None` 또는 명시적 정렬 sentinel로 보존했다.
- `scripts/ops/crypto_desk.py`
  - 비용 차감 net은 실현손익·수수료·펀딩이 모두 계측된 경우에만 산출한다.
  - 브리핑의 건수와 최근 성과를 결측 보존·KST 7달력일 계약으로 변경했다.
  - replay 진행률·Content-Length 처리에서 결측 0 대입을 제거했다.
- `scripts/ops/desk_ui.html`
  - 시각 표시를 `fmtDeskTime` 하나로 통합하고 항상 `KST`를 붙인다.
  - `fmtDeskTime`은 숫자 epoch와 timezone-aware 문자열만 받고 naive 문자열은 결측 처리한다.
  - 경제 캘린더·오늘의 촉매·미국 시장은 서버의 `time_axis`를 읽어 KST + ET + EST/EDT +
    `DST 적용/미적용`을 표시한다.
  - 미국 시장 헤더는 `조회 시각`, 각 지수 행은 `source_time` 기반 `원천`으로 분리하고 감사 fold도
    행별 원천시각을 인용한다.
  - UTC 원문은 닫힌 `원천·시각·결측 감사` details 안에서만 표시한다.
  - 공통 `MISSING_DISPLAY`, `countDisplay`, `calendarMetricDisplay`를 적용하고, `observed_zero`를
    최근 7일 표와 일별 차트 툴팁이 실제로 읽어 `관측 0`으로 구분한다. S16-e 이전에는 실제 위젯이
    없으므로 `unproducedDisplay`와 범례를 제거했다.
  - `Number(null) → 0` 간접 경로와 bare em dash도 계산값 영역에서 제거했다.
  - 일별 7/30일 필터는 경과 168/720시간이 아니라 마지막 7/30개 KST 달력일 행을 사용한다.
- `tests/test_crypto_desk.py`
  - 결측/관측 0 UI 소비와 0 fallback 정적 allowlist를 유지하되, 미생산 헬퍼의 자기참조 단언을
    제거했다. census 정규식은 `setdefault(..., 0)`까지 포함하며 정확히 11행임을 잠근다.
- `tests/test_desk_direction_axes.py`
  - 이번 계약에서 금지된 `elapsed_min || 0`을 요구하던 기존 정적 단언을
    실측 3필드 확인 + 결측 표시 단언으로 교정했다.
- `tests/test_desk_time_axis.py`
  - §6-5·§6-6 테스트를 설계대로 분리하고 DST, 공통 시간축, 완전 ISO 최근행, 미국 시장
    원천/조회 분리, naive 문자열 거부, 원장 이전 결측/이후 관측 0, PnL 하한을 잠갔다.
- `pipeline/results/session_20260908_s16b_time_axis_missing_rule.md`
  - 본 구현·검증 증거다.

경계 준수: `00_auto_trade/**`와 `tests/auto_trade/**`의 병렬 S03 변경은 수정·정리하지 않았다.
`data/**`, `config/**`, `.env`, 봇, `./ctl`도 건드리지 않았고 commit·데스크 재기동을 수행하지 않았다.

## 2. `or 0` 전수 목록

착수본 대비 diff에서 금지 패턴을 제거한 줄은 72개다
(`crypto_desk.py` 8, `desk_data.py` 38, `desk_ui.html` 26; 한 줄에 복수 표현이 있을 수 있음).

### 2-1. 교체

| 파일 | 제거한 전수 범주와 원 표현 | 교체 계약 |
|---|---|---|
| `crypto_desk.py` (8줄) | `funding or 0.0`; 오늘 `good/regret/unevaluable/net_r_n`의 `.get(..., 0)`; 심볼별 `count`의 `.get(..., 0)` 2줄; `started_epoch or 0`; `Content-Length or 0` | 펀딩 포함 필수항목 미계측 시 net=None+사유; 건수는 공통 결측 문자열; 진행률은 시작시각 없음; Content-Length는 헤더 부재만 HTTP 의미상 0 |
| `desk_data.py` — 시각·매크로 | `premium.time or 0`; Yahoo `gmtoffset or 0`; `surprise or 0.0` 2줄; `live_structure.age_s or 0.0` 2곳 | 원천 시각 None; NY 시간은 `to_new_york`; surprise 0은 명시적 일치, None은 결측; age None 보존 |
| `desk_data.py` — 구조·진행 | `_tf_seconds(tf) or 0` 2곳; `strength or 0.0` 2곳; `distance_pct or 0.0` 2곳; `progress or 0.0`; `elapsed_min/progress_pct or 0.0` 3줄 | 유효 TF/강도/거리만 계산하며 정렬은 별도 sentinel; 진행 0은 실측일 때만 표시, 결측은 None |
| `desk_data.py` — 성과·진단 | `avg_win_r/avg_loss_r or 0.0` 2줄; `int(v or 0)`; 거절 `count or 0` 4줄; `n or 0` 정렬 | 유효 표본만 기대값 산출; 손상 건수는 건너뛰거나 결측; 0건은 producer가 실제 집계한 경우만 유지 |
| `desk_data.py` — LLM·replay | `shadow.total/success/fallback or 0` 3줄; `closes/candidates/entry_fills or 0` 3줄; `batch_version or 0`; `net_r or 0` 정렬 | producer 부재는 unavailable/None; 성적표 결측은 unmeasured; 정렬만 명시적 무한대 sentinel 사용 |
| `desk_data.py` — 저널·컨텍스트 | `int(total or 0)`; `int(count or 0)`; 상황·액션 누적의 `int(count or 0)` 2줄; `batch_version or 0`; `net_r or 0.0` | SQL COUNT 실측만 int 변환; 손상 값 제외; stale/net-R 정렬은 타입 검사 + sentinel |
| `desk_ui.html` — 건수·고래 | 대기 `queued || 0`; 고래 long/short notional `|| 0` 4개; `wallet_count ?? 0`; 순명목 `|| 0` 2개; cohort 4개 `|| 0`; `today_exit_count ?? 0` | 측정값만 합산·정렬; 결측 셀은 공통 표시; 오늘 0건은 `=== 0`, 미계측은 별도 분기 |
| `desk_ui.html` — 상태·차트 | source row `row_count ?? 0`; `touch_count || 0`; candle `volume || 0` 3줄; `evidence_balance || 0`; `decisive_group_count || 0` | 값/시각 결측을 표시; candle volume은 측정된 0만 유지하고 결측 봉은 막대에서 제외; 독립기여 n 결측 보존 |
| `desk_ui.html` — 구조·진행 | history `bar_count || 0`; `progress_pct || 0` 3줄; 품질 census 6개 `|| 0`; level 정렬 `price || 0`; `strength || 0`; momentum elapsed/target/progress 3개 `|| 0` | countDisplay/isNum 사용; 정렬 sentinel; 진행 0과 결측 분리; bare em dash 제거 |
| `desk_ui.html` — replay·LLM | `ticks_done || 0`; `rv.count || 0`; `ms.total || 0` | producer 수치를 직접 표시하고 None은 `— / 계측 없음` |

### 2-2. 관측된 0 유지

- `funding_pnl=0.0`은 그대로 유지되어 비용 차감 net을 산출한다.
- 생산된 오늘 건수가 0이면 `=== 0` 분기로 “0건”을 표시한다. None은 별도 결측 분기다.
- KST 무거래일은 `count=0`, `net_r_sum/pnl=0.0`, `observed_zero=true`로 명시한다.
- 실측 candle volume 0, score/count 0, SQL `COUNT(*)=0`은 값으로 유지한다. 결측 candle은 차트에서 제외한다.
- “제안 실행 0”, `order capability 0` 같은 정책 문구의 숫자 0은 데이터 fallback이 아니므로 유지한다.

### 2-3. 최종 allowlist 11개

최종 정적 검색에 잡히는 항목은 아래 11개뿐이며 모두 **실제 관측 건수의 카운터 초기값/범주 조회 또는
절단 메타데이터 초기값**이다.
`or 0`, `|| 0`, `?? 0`은 0건이다.

| 허용 표현 | 사유 |
|---|---|
| `queue_state_counts.get(state_kr, 0)` | 시나리오 상태 행을 보며 누적하는 카운터 초기값 |
| `counts.get(q, 0)` | 관측 품질별 행 누적 |
| `kinds.get(k, 0)` | 관측된 아쉬움 유형 누적 |
| `kinds.get("premature_stop", 0)` | 생산된 유형 분포에서 해당 범주 미발생=관측 0 |
| `kinds.get("missed_runner", 0)` | 생산된 유형 분포에서 해당 범주 미발생=관측 0 |
| `queue_count.get(sid, 0)` | 전략별 실제 대기행 누적 |
| `queue_count.get(spec.strategy_id, 0)` | 생산된 전략 roster의 대기행 미발생=관측 0 |
| `situations.get(situation_code, 0)` | SQL로 읽은 관리 상황 건수 누적 |
| `actions.get(action_code, 0)` | SQL로 읽은 관리 액션 건수 누적 |
| `verdicts.get(verdict, 0)` | 읽은 replay 성적표 판정 건수 누적 |
| `section.setdefault("omitted_count", 0)` | 컨텍스트 절단 메타데이터의 누락 건수 초기값 |

## 3. ET+DST 계산 경로

1. 캘린더 일정, 공식 발표시각, 실제 발표/수신시각, Yahoo 마지막 체결시각, 현재 미장시각을
   timezone-aware instant로 받는다.
2. `desk_data._desk_time_axis`가 KST는 S02 `KST`로, ET는 S02 `to_new_york`로 변환한다.
3. ET datetime의 `tzname()`과 `dst()`로 `EST/EDT`, boolean `dst`,
   `DST 적용/미적용`을 만든다. 고정 -5/-4 오프셋은 없다.
4. payload의 `time_axis/official_time_axis/received_time_axis/source_time/us_market_time`을
   UI `timeAxisText`가 소비한다. `source_time`은 원천 최종체결, `us_market_time`은 조회시각이다.
5. `utc_iso`는 행별 `source_time`을 받은 `timeAuditFold`의 닫힌 `원천·시각·결측 감사`에서만 소비한다.

## 4. 추가·교정 테스트

- 미국 DST 시작: `2026-03-08 06:59Z EST` → `07:00Z EDT`.
- 미국 DST 종료: `2026-11-01 05:59Z EDT` → `06:00Z EST`.
- 캘린더와 매크로 발표의 공통 시간축/공식 시간축 배선.
- 펀딩 None은 net 미산출, 펀딩 0.0은 net 산출.
- 첫 원장일 이전 결측과 이후 무거래일 관측 0을 함께 가진 KST 연속열, 중간 무거래일 누적손익 carry.
- 06/gate/manage 최근행의 완전한 aware ISO와 시각 문자열 절단 부재.
- Yahoo 현물·선물 `source_time` 보존, 미국 시장의 행별 원천시각/헤더 조회시각 분리.
- naive 문자열은 결측, aware ISO는 KST로 변환하는 `fmtDeskTime` Node 실행 테스트.
- 단일 KST 포맷터, visible UTC 라벨 부재, UTC 감사 fold 존재.
- 결측과 실제 관측 0 분기, 간접 `Number(null)` 방지.
- 세 대상 파일의 zero fallback 정적 allowlist 11행.
- 기존 방향축 테스트의 금지 `elapsed_min || 0` 기대값 교정.

## 5. 검수 반영

| # | 판정 | 반영 내용 |
|---|---|---|
| 1 | **반영** | 06 리스크의 `05:12` 절단을 제거하고 gate/manage의 `[:16]` 변종 2건도 같은 aware UTC ISO 계약으로 교체했다. Desk payload의 `[11:16]` 및 `"ts"` 슬라이스 최종 0건이다. |
| 2 | **반영** | 미국 시장 각 행이 Yahoo `source_time`을 렌더하고 행별 감사 fold도 그 원천시각을 읽는다. 헤더의 `us_market_time`은 `조회 시각`으로 명시했다. |
| 3 | **반영** | 첫 유효 원장일을 계산해 그 이전은 `None/observed_zero=False`, 이후 빈 날만 `0/observed_zero=True`로 만든다. 표와 차트가 `observed_zero`를 소비한다. |
| 4 | **반영** | 실제 위젯 없이 범례에서만 쓰이던 `unproducedDisplay`와 범례를 제거하고 tautology 테스트를 UI 소비 계약으로 대체했다. 미생산 표시는 S16-e 소유다. |
| 5 | **반영** | `fmtDeskTime`의 naive→UTC 추정을 제거하고, naive 결측/aware KST 변환을 Node 실행 테스트로 검증했다. |
| 6 | **반영** | zero census에 `setdefault(..., 0)`을 포함하고 allowlist 실수를 10→11로 바로잡았다. |
| 7 | **반영** | §6-5·§6-6 및 이번 시간축 회귀를 `tests/test_desk_time_axis.py`로 분리했다. |

검수자가 기각한 `or 0` 조작 0건, 고정 오프셋 0, DST 날짜, UTC 격리, 관측 0 보존,
direction axes 강화, HTML 전체 무결성은 그대로 유지했다.

## 6. 검증

실행 명령:

```powershell
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/test_crypto_desk.py tests/test_daily_self_review.py tests/test_desk_active_plans.py tests/test_desk_direction_axes.py tests/test_desk_time_axis.py
```

요약행:

```text
214 passed in 27.66s
```

추가 검증:

- 첫 실행은 샌드박스 밖 기본 pytest temp 루트 접근이 거부돼 134개 setup error가 났다. 저장소 내부
  전용 `PYTEST_DEBUG_TEMPROOT`로 격리한 뒤 위 명령 본문을 그대로 재실행해 통과했고 임시물은 제거했다.
- 변경 Python 파일 `py_compile` 통과.
- Ruff fatal 선택 `E9,F63,F7,F82` 통과.
- `desk_ui.html` inline JavaScript를 Node `vm.Script`로 파싱 통과.
- zero fallback 정적 검색은 allowlist 11개와 일치.
- 저장소 전체 exact `[11:16]` 0건, Desk payload `"ts"` 문자열 slice 0건. 남은 일반 절단은
  달력일 버킷 또는 CLI/독립 리포트의 짧은 직접 표시이며 Desk `fmtDeskTime` 소비 producer가 아니다.
- 변경 파일 대상 `git diff --check` 오류 0건.

사용 스킬: `executing-plans`, `root-cause-trace`, `variant-analysis`. 구현·검수는 lead가 직접 수행했으며
외부 실행·live probe는 하지 않았다.

## 7. 미해결

- 코드·계약·지정 회귀 기준 미해결 0건.
- 운영 중인 :9103 데스크는 지시대로 재기동하지 않았다. Python payload 변경 반영을 위해 lead 재기동이
  필요하다. HTML은 서버가 요청마다 디스크에서 읽으므로 다음 요청부터 반영된다.
- 병렬 S03 워킹트리 변경은 모두 보존했다. 이 세션은 commit/reset/checkout/clean 대상에 포함하지 않았다.

END_OF_S16B_FIX
