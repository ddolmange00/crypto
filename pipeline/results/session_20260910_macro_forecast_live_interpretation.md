# 2026-09-10 지표 예측·인물/고래 해석 운영 반영

대표님 요청: 과거 지표 수집과 예측, 불안정한 인물/고래 LLM 배선 수정, Desk 재시작 승인. 자동매매 탭은 이후 설계 토론이며 착수 승인은 별개다.

## 원인과 변경

- 활성 shell의 다음 발표 선택이 내림차순 발표 목록의 첫 미래 행을 선택해 가까운 9월 대신 11월을 표시했다. 미래 이벤트를 오름차순으로 선택하고 동일 이벤트에만 설문값을 결합한다. 기존 8월 대상 설문 3.4는 이미 수집돼 있었다.
- 기존 CPI 1,363개월 이력은 존재했다. 1년 확대/큰 차트와 다른 지표의 짧은 이력이 밀도를 낮췄다. 공식 월별 이력을 CPI·근원 CPI·고용·실업률·임금·실효금리 6종으로 확장했다. 실효금리 월평균과 FOMC 정책금리 결정을 구별한다. 기본 3년, 300px 상세 차트, 중간 월 축과 결측 수를 표시한다. 결측 월은 보간하지 않는다.
- 기존 FRED 수집 경로에 Cleveland Fed 공식 공개 JSON을 결합했다. CPI는 CPI Inflation, 근원 전월비는 Core CPI Inflation 시리즈를 명시 선택하며 vline 카테고리를 제외해 날짜/값을 맞춘다. 원문 대상월과 관측일을 보존하고 원문에 없는 시간대를 만들지 않는다. 지표별 실패는 명시하되 다른 지표 성공 자료는 보존한다.
- 통계 예측은 유효한 인접 월 쌍 36건으로 AR(1)/전월 유지 기준을 학습하고, 과거 12건 선택 구간 뒤 별도 12건으로 오차를 측정한다. 결측을 건너뛴 쌍을 만들지 않는다. 현 수집 vintage 검증이지 당시 발표 직전 데이터로 재생한 성적이 아니다. 80% 오차 범위는 작은 검증 표본의 경험적 범위이며 미래 커버리지 보장이 아니다.
- 화면에서 설문·공식 나우캐스트·통계 모델을 구분한다. 대상월/학습말월 불일치는 경고/제외한다. 연은 점선에는 다른 통계 모델의 오차 범위를 씌우지 않는다.
- 인물 해석의 근거 검증은 날짜의 July→7월, 초 이하를 생략한 시각을 새 숫자로 오판했다. 보존된 근거의 유효한 날짜/시각 구성요소만 허용하며 임의 숫자/새 환산값 검증은 유지한다. 큐는 종류별 순환으로 고래 기아를 줄이고 고래 자산별 최신 head를 다시 확인한다. 고래 입력은 최근 이력·모집단·수집 범위를 함께 전달하고 명목 변화와 자금 유입을 구별하도록 한다.
- 현재 해석 실패/대기 때 직전 유효 해석을 시각과 함께 구분해 표시한다. 현재 근거의 해석으로 위장하지 않는다. 오류 상세는 펼침 안에 둔다.

## 실제 수집·재시작·화면 검증

승인된 실제 수집 명령:
```
.venv-win/Scripts/python.exe -B -X utf8 scripts/macro/fetch_macro_releases.py --monthly-history C:/Users/ddolm/orca/crypto/data/reference/macro_monthly_history.sqlite3
.venv-win/Scripts/python.exe -B -X utf8 scripts/ops/crypto_desk.py --teardown
.venv-win/Scripts/python.exe -B -X utf8 scripts/ops/crypto_desk.py --ensure
```

14:43:24Z 수집 결과: 6종 5,306개월, 오류 없음, Cleveland 두 시리즈 OK. receipt: `%TEMP%/macro-production-receipt-818qxphc/receipt.json`. 실행 전 원장 백업은 `%TEMP%/desk-approved-restart-backup-68bxwagp`에 보존했다.

Desk 58004→26136. 독립 봇 PID 28476/40116 유지. 23:50:30 KST `/api/status`: data_ok=true, bot_alive=true, autotrade_enabled=true, kill_active=false, open_positions=5. 봇 제어/매매 설정 변경 없음.

독립 실제 브라우저 검증: 다음 CPI 2026-09-11 21:30 KST, 8월 설문 3.4%, 연은 3.37583994813757%(표시 3.38%), 통계 3.36%를 구분. CPI 전체 1,363개월/유효 1,350개, 기본 3년 35개 관측/1개월 결측. 데스크톱/375px에서 확인, JS/HTTP 오류 0. 증거 `%TEMP%/desk-live-macro-568489a9/{evidence.json,markets.json,macro-1920.png,macro-375.png}`. 달력의 공식 일정 대조 상태 `UNRECONCILED_OFFICIAL_SCHEDULE`은 별개로 남아 있다. 최근 이벤트 선택 교정을 공식 일정 대조 완료로 주장하지 않는다.

## 회귀 검증

```
.venv-win/Scripts/python.exe -B -X utf8 -m pytest tests/test_desk_historical_series.py tests/test_desk_interpretation.py tests/test_briefing_observations.py tests/test_desk_navigation_data.py -q
node tests/desk_briefing_harness.cjs
```

Python 145건 전부 성공(exit 0; 수집 29·해석 68·보존 45·navigation 3). 오프라인 브라우저 30검사/40상태, 오류 0. `%TEMP%/desk-briefing-ipob3X/browser.json`. 실제 모델 TEMP 재생은 인물 2건/고래 2건 ready, 최종 실패 재시도 2건 모두 성공: `%TEMP%/desk-content-multi-local-eecbsl40/final-results.json`. 운영 원장의 실제 모델 결과는 아래 후속 증거로 구분한다.

추가 navigation 하니스 통과: 지표 첫 표시47ms, 운영 중복조회0, 진행 중 중복GET0, 관찰차트 보존, 오류0. `%TEMP%/desk-navigation-s6tqBo/navigation.json`. `git diff --check` exit0(LF/CRLF 안내만).

## 운영 LLM 1차 검증과 후속 발견

`%TEMP%/desk-runtime-drain.py`가 기존 `drain_pending(..., limit=5)`와 실제 local `generate_json`을 사용했다. 5호출/147.5초, 인물·뉴스·고래 각1건 ready. 별도 roster는 숫자 근거 검증 실패로 정상 해석에 노출하지 않았다. 증거 `%TEMP%/desk-runtime-drain-pt5zjn59/{drain.json,receipts.json,people-detail.json,whales-detail.json,markets-final.json,cohort-final.json}`.

인물 receipt173 `ev_558ce435abb96965940edbe260d69db669110e0b79011eb6058efa70a2913d6c`: 목록·상세·저장근거digest 일치. 실제1920/375 화면 한국어·해석완료·방향/조건/반대 항목, 오류0. `%TEMP%/desk-live-people-ef97f311/evidence.json`. 전체24건 완료를 뜻하지 않는다. 이 표본의 조건 문구가 사실 반복에 가까운 점을 발견해 prompt 보완 입력으로 채택했다.

고래 receipt175 AERO는 생성/저장은 성공했지만 현재87개 목록에서 사라진 자산이었다. 과거 모집단 자산의 head가 후보에 남는 경계를 발견했다. 이 표본만으로 현재 고래 UI 복구를 주장하지 않으며 후보 선정 보완 후 실제 화면 검증이 필요하다.

## 자정 후 대기열·처리량 보완

독립 검수에서 30분/5호출은 87고래+24인물만으로도 마지막 배치까지 최소11시간임을 확인했다. 종류 순환만으로는 주요 자산의 새 관측이 작은 미처리 자산 뒤로 밀렸다. 현재 관측 모집단의 노출 규모 상위2개·최신 뉴스1개·최신 인물1개·오래 기다린 나머지1개에 첫 호출을 배분한다. 발행 시각과 수집 순서를 구별하고, 보정 재시도가 다른 자료의 첫 호출을 소모하지 않도록 한다. 특정 자산 문자열 분기 없이 기존 후보/원장을 사용한다.

동일 `llm-scheduler` lane을5분 주기로 깨우고, 영속된 전체 실행 receipt의 시작시각 기준 기존30분 주기를 유지한다. 중간에는 같은 `ollama_desk_brief.py --content-only`가 최대5호출로 저장자료만 해석한다. 전체 브리핑/관리 shadow/매매 회고는 기존 주기다. 새 LLM lane·동시 실행 경로·환경값을 만들지 않았으며 기존 슬롯 간 RUNNING 차단을 유지한다. `full_cycle=false` receipt가 전체 주기를 미루지 않고 재시작/구 receipt도 구분함을 검증했다. 이 주기는 기동 시도 간격이며 모델 지연·검증 실패까지5분 이내 완료를 보장하지 않는다.

독립 검수: 새 중대 결함 없음, 임시 DB8검사 통과. root의 scheduler/Windows51검사 통과. 정규15:00 UTC worker는 인물·ETH·뉴스·observe·인물5건 ready/오류0, 별도 종합 desk_brief는 숫자2.6 근거 검증 실패로 이전 정상 결과 보존. 관리 shadow/매매 회고는 성공. ETH는 후속 새 모집단에서 pending이 됐지만 상세의 직전 유효 해석으로 실제 receipt178을 반환했다. `%TEMP%/desk-current-whale-verified-l5a4ajen/`.

## 최종 운영 반영

두 번째 승인 재시작: Desk26136→13208, 봇 독립 유지. 00:09:32 KST status data_ok/bot_alive/autotrade_enabled=true, kill_active=false, 포지션5. 현재 코드 통합 검증:
```
.venv-win/Scripts/python.exe -B -X utf8 -m pytest tests/test_crypto_desk.py tests/test_desk_route_contract.py tests/test_desk_jobs.py tests/test_windows_desktop.py tests/test_desk_interpretation.py tests/test_desk_historical_series.py tests/test_briefing_observations.py tests/test_desk_navigation_data.py -q
```
333건 통과(exit0). 마지막 비교구간 prompt 보완 후 해석71건 재통과. `git diff --check` 통과.

재시작 후 자동 콘텐츠 실행75.2초: 인물183, ETH184, 뉴스185, BTC186 ready; 오래 대기한 trade187은 숫자 검증 실패(4성공/1실패). ETH/BTC의 현재 목록·상세 API 모두ready. `%TEMP%/desk-final-auto-content-bqpnw4wm/{BTC.json,ETH.json,people.json,cohort.json,receipts.json,status.json}`. 실제 ETH/BTC1920/375 화면의 한국어·근거digest·관측시각·직전해석 구분을 독립 검증했다(JS/HTTP오류0). 각자 전체이력565개/모델 최근6개. `%TEMP%/desk-live-whales-b5c8b56b/evidence.json`.

사용자 캡처 SOL까지 확인하기 위해 기존 `/api/llm/refresh`에 same-origin/header를 갖춘 정상POST를1회 실행했다. 별도 drain/동시 모델 경로를 만들지 않았다. 해당15:10슬롯의 SOL191 `ev_e18c8e84128e55cc0178414827b11802ad135526cd208ad3d03e20ab9bef97cd`, 00:11:49KST 생성, 현재목록/상세ready. 숏우위의 조건부 해석·지속확인·13개표본/가격/구성변화 한계. `%TEMP%/desk-sol-real-ready-v7a_4sxp/{SOL.json,cohort.json}`. 같은 회차 HYPE는 숫자 검증 실패로 정상결과에 포함하지 않는다.

전체87자산/24인물이 모두완료됐다는 의미는 아니다. 최근관측이 갱신되면 현재pending+시각이 표시된 직전유효해석이 노출될 수 있다. 마지막 추가prompt는 비교양끝 관측시각·직전과구간시작 구별·모집단변경시 연속동일지갑추세 금지를 명확히 했으며, 기존 유효해석은 강제로 다시 만들지 않았다. 이후 child실행이 새prompt를 읽는다. 15:11:57의 API 인메모리 running=false와 영속실행claim 차이를 관찰했으므로 중복방지의 권위는 기존 영속lane/claim이다(표시플래그만으로 무실행을 단정하지 않음).

SOL 최종1920 실제화면 독립검증도 통과: 근거/digest일치, 관측00:00·생성00:11:49, 숏우위·확인조건·표본한계, JS/HTTP오류0. `%TEMP%/desk-live-sol-5ac2c28a/{SOL-1920.png,evidence.json}`.

남은 별도 상태: 일부 과거/부수페이지 해석의 숫자검증 실패, 달력 공식일정대조 UNRECONCILED. 자동매매 탭 변경은 설계 승인대기다.

## 출처·역할

- 공식 설명: https://www.clevelandfed.org/indicators-and-data/inflation-nowcasting
- CPI JSON: https://www.clevelandfed.org/-/media/files/webcharts/inflationnowcasting/nowcast_year.json?sc_lang=en
- 근원 JSON: https://www.clevelandfed.org/-/media/files/webcharts/inflationnowcasting/nowcast_month.json?sc_lang=en
- 역할: lead(UI·통합·재시작), researcher(공식 수집·통계 예측), test_contracts(LLM 계약·실제 모델), qa(공식 출처·예측 독립 검수·실제 브라우저). 스킬: impeccable, root-cause-trace, safe-probe, agent-reach. 의존성 설치/환경값 변경/주문 경로 변경 없음.

자동매매 구성은 DESIGN_DESK_V2 §18의 운영/분석/전략 제안을 유지하며 미착수다.
