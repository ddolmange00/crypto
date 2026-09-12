# 2026-09-10 브리핑 시장통합·지표 탐색·개별 해석

대표님 요청의 구현과 격리 검증을 완료했다. 실제 앱 재시작과 실모델 생성은 수행하지 않았다. 엔진 Phase와 주문·위험·학습 경로는 변경하지 않았다.

## 적용

- `scripts/ops/desk/shell.html`: 오늘 AI → 크립토/미국 통합 시장 → 포지션 → 계정 → 일정/뉴스/고래 순서. 크립토 가격·24h·대금·호가·RS 중복 제거. 미국 원천·시각·결측 감사는 통째로 접고 문제 한 줄 표시. 각진 테두리, 기존 가용폭·사이드바 유지. 흐름 탭은 오늘로 흡수.
- 상세 깔때기·결정은 기존 자동매매 저널로 모으고 최근 KST 달력일과 성과·비용도 자동매매에 배치했다.
- 지표 종류별 목록과 선택 상세: 실측·이전·예상·발표시각, 1/3/5년/전체 차트, 결측선 단절, 예상 점선, 12행 역사 페이지. 날짜마다 독립 카드가 생기지 않는다.
- 뉴스·인물은 6개 목록/선택 상세. 원문과 한국어 요약·조건부 방향·반대 근거를 분리. 고래는 자산별 순명목 차트·기간 선택·모집단/coverage 경고·해석.
- `desk_data.py` → 기존 `capture_response` → `desk_interpretation.drain_pending` → 기존 모델 생성 → `/api/interpretation` 소비 경로. 근거ID·digest 검증, 제목만 있는 자료의 한계 표시, 실패 재시도, 성공 중복 생성 방지. 고래 모델 입력은 해당 자산 최근6회로 제한.
- `crypto_reader.py`의 읽기 전용 macro/whale history를 기존 markets/cohort 응답에 연결. 별도 historical reference DB를 기존 실시간 발표 원장과 분리했다.

## 스톡봇과 디자인 근거

읽기 전용으로 `C:/Users/ddolm/orca/stockbot-v3/dashboard/templates/desk.html`의 `MACRO_IND_INFO`, `macroCalSeries`, `macroNextRelease`, `macroLineSvg`, `openMacroIndicator`를 확인했다. 지표 선택→실측 차트→다음 발표/예상→세부 해석 흐름을 적용했다. 스톡 CPI SA MoM과 크립토 CPI NSA YoY를 혼합하지 않는다. 기간 버튼은 이번 구현에서 추가했다.

shadcn 공식 chart 문서와 로컬 UIUX archive ATLAS의 데이터 밀도·선택 상세 사례를 참고했다. 자세한 출처/채택 범위는 DESIGN_DESK_V2 §14. 사용 스킬: impeccable, agent-reach 및 앞선 명세/격리 원칙 specify·writing-plans·safe-probe.

## 실제 확보한 역사자료

공식 FRED BLS 계열 [CPIAUCNS](https://fred.stlouisfed.org/series/CPIAUCNS), [CPILFESL](https://fred.stlouisfed.org/series/CPILFESL)의 CSV를 확보했다. BLS bulk는403이었다.

| 자료 | 기준월 범위 | 원지수 월수 | 계산 가능한 변화율 |
|---|---|---:|---:|
| CPI NSA YoY | 1913-01~2026-07 | 1363 | 1350 |
| Core CPI SA MoM | 1957-01~2026-07 | 835 | 832 |

`data/reference/macro_monthly_history.sqlite3`(659456bytes, SHA256 `965bb3c25c15caf5fe8a08f1b3840e27554bfebe9116311abab812a947e5029c`)와 `data/reference/macro_history_sources/{CPIAUCNS,CPILFESL}.csv`에 저장했다. 이 경로는 gitignored이므로 저장소 이관 시 별도 보존한다. 재수집 명령:

```powershell
.venv-win/Scripts/python.exe -B -X utf8 scripts/macro/fetch_macro_releases.py --monthly-history data/reference/macro_monthly_history.sqlite3
```

수집 시점 vintage이며 최초 발표치가 아니다. 이전값도 같은 vintage의 전월 변화율이다. 과거 예상/당시 이전값/발표시각을 만들어 넣지 않았다. 기존 발표 원장에서 kind·기준월·단위와 발표 전 관측이 확인된 예상치만 결합하고, 현 vintage 실측으로 역사 surprise를 새로 계산하지 않는다.

## 실행 검증

아래는 설치된 프로젝트 Python과 Playwright, 임시DB·fakeLLM·전 API fixture를 사용했다. 운영 GET의 증거 저장을 피하도록 브라우저 모든 API 요청을 가로챘다.

```powershell
.venv-win/Scripts/python.exe -B -X utf8 -m pytest tests/test_crypto_desk.py tests/test_desk_route_contract.py tests/test_desk_journal_route.py tests/test_desk_trade_journal.py tests/test_desk_rejected_journal.py tests/test_desk_replay_dates.py tests/test_desk_interpretation.py tests/test_desk_time_axis.py tests/test_desk_active_plans.py tests/test_desk_direction_axes.py tests/test_desk_historical_series.py -o addopts= -q --tb=short -p no:cacheprovider --basetemp C:/Users/ddolm/AppData/Local/Temp/desk-editorial-final
# 429 passed in 79.94s
.venv-win/Scripts/python.exe -B -X utf8 -m pytest tests/test_briefing_observations.py tests/test_hyperliquid_dashboard.py -o addopts= -q --tb=short -p no:cacheprovider --basetemp C:/Users/ddolm/AppData/Local/Temp/desk-editorial-history-final
# 36 passed
node tests/desk_chart_harness.mjs
# ACTIVE inline 47/47
$env:NODE_PATH='C:/Users/ddolm/AppData/Local/npm-cache/_npx/e41f203b7505f1fb/node_modules'
$env:DESK_BROWSER_OUT='C:/Users/ddolm/AppData/Local/Temp/desk-editorial-6flrl8no'
node tests/desk_briefing_harness.cjs
# 40 화면/폭 조합, 13 기능검증, console 오류/페이지 overflow/계정 내부 overflow/패널 겹침 0
```

인라인 script 추출 후 `node --check` 통과. 독립 QA가 발견한 375px 계정 strip의 column 자동흐름을 row로 수정하여 실제 2열로 복원했다. 기간·단위·실측 결측·예상 분리, 페이지/선택 보존, 원문 HTML escape, 늦은 응답·잘못된 evidence를 검증했다. 동시 편집 중 inspect.getsource 위치가 어긋나 발생한 테스트3건은 코드 정착 후 위429개 재실행에서 통과했다.

## 검수·보존·한계

- lead: 화면 통합, 데이터 계약/호출부 재대조, 회귀·문서. researcher: 공식 역사 수집/reader·저장 계약/시간과 모집단 검증. test_contracts: 개별 LLM 생산자/소비자·실패/중복/근거 검증. qa: 독립 브라우저 검수, 모바일 결함 채택·보완 후 재검증.
- 착수 hash와 비교해 변경된 tracked 파일은 위 표시용 코드/명세/관련 테스트 범위뿐. 기존 dirty builder, Ollama producer, 비활성 desk 모듈 등은 그대로 보존했다. stock-side는 읽기만 했다.
- 실제 서버는 앞선 GET에서 연결 거부였다. 앱·봇·collector를 시작/재시작하지 않았으며 실모델 한국어 생성은 미확인이다. 실제 출력이 없으면 화면은 생성 대기/실패를 표시한다.
- 고래는 저장 관측 이력을 모두 전송하고 UI에서 기간을 선택한다. 장기 전송량 상한은 아직 없으며, 원장 삭제 없이 자산/기간/커서/coverage 계약으로 개선할 후보를 PLAN에 기록했다.
- 저장소 전체 테스트 통과나 자동매매 수익 개선을 주장하지 않는다. 비활성 모듈 호환 검증의 선재 실패는 이전 세션 결과에 그대로 남겼다.
