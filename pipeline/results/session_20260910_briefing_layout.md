# 2026-09-10 브리핑 정보구조·5페이지 기능명세

## 결과·범위

복원된 기존 5페이지(브리핑·관찰·자동매매·백테스트·자가발전)를 조사하여 `01_flow_V3/DESIGN_DESK_V2.md` §13에 위젯·필드·조작·예외·API/생산자 기능명세와 페이지별 배치 제안을 작성했다. 공통 shell와 브리핑 UI를 구현했다. 다른 4페이지는 공통 폭·위젯 가독성·메뉴를 개선하고 기존 도메인 조작을 보존했다.

- AI 방향 요약/다가오는 발표 → 계좌/오늘 성과 → 현재 포지션/주의 → 시장 근거 → 봇 활동/성과/비용 → 뉴스/고래/달력/출처.
- AI 전체 근거는 펼쳐 읽기. 기존 생성 결과를 배치만 바꿨으며 모델·프롬프트는 변경하지 않았다.
- 기존 일정으로 다음 3개 발표와 남은 시간을 추가하고 상세 페이지로 연결했다. 응답 조립 시각을 원천 신선도로 오인하지 않도록 구분했다.
- 사이드바 접기/펴기·선호 저장·키보드·모바일 선택 후 접힘. 표시된 ATLAS 텍스트 제거.
- 고정 최대폭을 없애고 12열/모바일 1열. 실제 카드 높이에 맞춰 행 점유를 계산하고 ResizeObserver로 재측정한다. dense 재정렬·카드 높이 강제 없음. 복수 매크로/인물 카드도 개별 패널로 배치한다.
- 깔때기 단계/오늘/전기간을 왼쪽 정렬하고 숫자와 유효·결측 설명을 별도 줄로 표시. 작은 화면은 표 내부 스크롤만 허용한다.
- 포지션 조회 실패와 정상 0건, 시장/일정/인물/원천 조회 실패와 정상 빈 데이터를 구분한다. 이전 응답은 최신 렌즈를 덮지 않는다.
- 기존 브리핑 콘텐츠 종류는 보존. 상세 깔때기/저널의 자동매매 이동, 비용의 성과 이동, 중복 시세표 통합은 명세에 제안으로만 기록했다.

## 실행 검증

증거 폴더: `%TEMP%/desk-briefing-redesign-7hjn5dcv`.

1. **활성 UI·API pytest 총 407 passed**: `test_crypto_desk.py` 110, `test_desk_route_contract.py` 20, 아래 데이터/원장 8파일 277. 합산은 서로 다른 테스트 파일 기준이며 중간 재실행을 중복 계산하지 않았다. 임시 archive fixture·basetemp를 사용했다.
2. **ACTIVE inline 차트 47/47**: `node tests/desk_chart_harness.mjs`와 해당 pytest subprocess. CDN 성공/실패/지연/무데이터·수치/마커·생산자 배선을 검증한다. 기존 미사용 모듈을 활성 shell에 덧붙이는 테스트 오염을 제거했다.
3. **Chrome fixture 55조합**: `node tests/desk_briefing_harness.cjs` — 375/768/1440/1920/2560 × 오늘/매크로/인물/고래/흐름/관찰/자동매매3뷰/백테스트/자가발전. page overflow 0, JS 오류 0. 12개 발표·20개 인물 스트레스, 카드 겹침, 메뉴 저장/키보드, 달력 이동, 펼침/포커스 유지, 부분 HTTP 실패, 포지션 미확인, 늦은 응답 무시를 추가 검증했다. 모든 API는 메모리 fixture, POST는 금지한다.
4. **독립 QA Chrome**: 1440/375/1920의 달력 펼침/scroll/focus·화면 크기 전환. 패널 겹침 0, JS 오류 0, ResizeObserver 안정화 확인. `independent_qa.cjs`.
5. `node --check` 추출 inline JS, `git diff --check` 통과. `before.json` SHA256 대비 실사용 코드 변화는 `scripts/ops/desk/shell.html`뿐. 추가 변경은 기능명세/계획/체크리스트/세션결과와 UI 테스트다. 엔진·서버·LLM·reader·기존 dormant JS·설정 변경 없음.
6. 실제 `http://127.0.0.1:9103/` GET은 **연결 거부(WinError 10061)**. 현재 실행 앱에서의 최종 확인은 미확인이다. 서버/봇/collector를 시작하거나 재시작하지 않았다. 앱 실행 시 현재 shell 파일을 읽는 기존 서버 계약은 보존했다.

```powershell
# UI 110+20 (최종 route 재실행은 새 ResizeObserver DOM stub 추가 후20 통과)
.venv-win/Scripts/python.exe -B -X utf8 -m pytest tests/test_crypto_desk.py tests/test_desk_route_contract.py -o addopts= -q --tb=short -p no:cacheprovider --basetemp "$env:TEMP/desk-briefing-redesign-7hjn5dcv/pytest-ui-final"
.venv-win/Scripts/python.exe -B -X utf8 -m pytest tests/test_desk_route_contract.py -o addopts= -q --tb=short -p no:cacheprovider --basetemp "$env:TEMP/desk-briefing-redesign-7hjn5dcv/pytest-route-final"
# 데이터·원장 277
.venv-win/Scripts/python.exe -B -X utf8 -m pytest tests/test_desk_journal_route.py tests/test_desk_trade_journal.py tests/test_desk_rejected_journal.py tests/test_desk_replay_dates.py tests/test_desk_interpretation.py tests/test_desk_time_axis.py tests/test_desk_active_plans.py tests/test_desk_direction_axes.py -o addopts= -q --tb=short -p no:cacheprovider --basetemp "$env:TEMP/desk-briefing-redesign-7hjn5dcv/pytest-regression"
node tests/desk_chart_harness.mjs
# 설치된 Playwright를 NODE_PATH로 사용, 신규 설치 없음
node tests/desk_briefing_harness.cjs
```

초기 실패와 보완: 차트 harness의 dormant 모듈 중복 선언을 활성/비활성 모드로 분리, S07 폐기 budget-bar CSS 제거, Node 단독 route stub에 ResizeObserver 추가. 브라우저 늦은응답 assertion은 비동기 레이아웃 style 속성까지 비교하던 것을 표시내용 비교로 바로잡았다(실제 sequence guard 유지).

**별도 비활성 호환성 한계:** 사용자 dirty 신형 모듈의 ⑤~⑧ 차트/성능/밝은테마 assertions를 삭제하지 않았다. `--dormant-modules --compat-shell <과거 모듈형 shell>` 별도 실행은 98/99이며 기존 `⑦ performance 필요한 API만 로드`가 추가 trade/journal 요청으로 실패한다. 이번 활성 화면의 실행 경로가 아니므로 해당 구현을 변경하지 않았다. 저장소 전체 테스트 green이나 실데이터 성능 검증은 주장하지 않는다.

## 검수 판정·역할

- lead: 기능명세 통합, shell 구현, 격리 브라우저/회귀/보존 확인.
- researcher: 브리핑 공통·렌즈·생산자/API 전수조사 및 데이터 의미 검수. 달력 hash 오동작·비오늘 계좌 누락·부분 실패 오표시 accepted → 수정.
- qa: 나머지 4페이지 조사, 독립 UI검수. 다중 카드 height100%·폴링 focus 손실 accepted → 수정. 최종 재검수 추가 결함 없음.
- test_contracts: 두 UI/API 테스트 파일 및 차트 harness를 실제 활성 source에 재배선. 서버/보안/archive 테스트 및 사용자 비활성 계약 보존.
- 스킬: impeccable, specify, writing-plans, safe-probe, agent-reach. 기존 제품 범위의 명세·레이아웃이며 자료조사 레퍼런스는 DESIGN_DESK_V2 §13에 기록했다.
- 엔진 Phase 순서/milestone 변경 없음. UI 최신 권위는 DESIGN_DESK_V2 §13과 이 결과. 이전 운영/기회 개편 및 §12 복원은 역사 이력으로 보존한다.
