# 2026-09-10 UI 위계 재검수

목적: 대표님 요청에 따라 현재 5페이지를 새 관점으로 검수하고 명확한 표시 결함부터 수정. 설계/남은 순서는 `01_flow_V3/DESIGN_DESK_V2.md` §15, 중앙 큐는 `PLAN.md`에 유지한다.

## 범위와 근거

- 사용 스킬: impeccable 제품 화면/critique. 이전 웹 조사로 업데이트한 정보 관계→정렬/타이포→필요한 경계 절차 적용.
- qa Assessment A: fixture 브라우저 40상태/13검사, 오늘/지표/자동매매/성과/백테스트 등 직접 캡처. `TEMP/desk-fresh-qa-99ce2203`.
- researcher Assessment B: 활성 HTML 정적 detector 5건(너비 transition3, 작은 상태점 glow1, 번호 advisory1). 숨겨진 번호와 목적 있는 상태점을 실제 과잉 장식으로 확대 판정하지 않음. 시스템 글꼴 토큰과 mono 잔존 확인. 실제 글리프 폴백은 미확인.
- 기존 상태 백업: `C:/Users/ddolm/AppData/Local/Temp/desk-hierarchy-5x4r3z4u/shell-before.html`. 이번 변경은 shell/브라우저 회귀/관련 문서만. 이전 dirty backend·엔진·데이터 변경 보존.

## 반영 및 검수 보완

- 브리핑 중첩 박스 제거, 일반 섹션은 구분선/제목, 시장 비교는 요청한 박스/중앙선 보존. 요약 gradient 제거, 서술 폭/한국어 줄바꿈 보완.
- AI crypto_state 중복을 첫 요약에서 제거하되 시장 해석과 펼친 근거에서 보존. 경고/시각/생성 상태 유지.
- 기본 UI 글꼴에 system-ui 포함, 수치 sans/tabular-nums, 성과 KPI 자동 여러 행/모바일 strip 두 열, 말줄임 해제.
- 호가 `obiRow`와 `renderOrderBookCard`: bid_share 가용과 별개로 imbalance 가용 검사. 누락 값을 0으로 추정하거나 NaN%로 출력하지 않음.
- 재검수 A에서 성과 내부 scrollWidth가1920폭에서2160인 상속 문제 발견(전체 페이지 overflow 검사에는 잡히지 않음). `grid-auto-flow:row` 명시로 수정. 긴 결측사유는 좁은 숫자칸에서 별도 보조행으로 이동.
- test_contracts 역할에 브라우저 회귀만 배타적 작성 위임. qa는 TEMP/read-only 시각 검수.

## 실행 검증

- `.venv-win/Scripts/python.exe -B -X utf8 -m pytest tests/test_crypto_desk.py tests/test_desk_route_contract.py -o addopts= -q --tb=short -p no:cacheprovider --basetemp <TEMP>/pytest-check`: **130 passed**.
- `node tests/desk_chart_harness.mjs`: **ACTIVE 47/47**. dormant 모드는 이번 검증에 포함하지 않음.
- `NODE_PATH=<설치된 Playwright 경로> node tests/desk_briefing_harness.cjs`: **16검사/40상태 통과, 브라우저 오류0**. `TEMP/desk-briefing-EjMDk2/browser.json`. missing/null/NaN/±Infinity/0/음수/양수 두 호가 렌더러 회귀, 긴 signed 금액 fixture로 성과 내부폭과 값 잘림 확인, crypto_state 기본화면 1회 노출 검증 추가.
- lead가 변경 하니스 assertion을 읽고 오늘1920 및 최종375 캡처를 직접 확인. `git diff --check` 통과.
- qa 최종 표적 검수3상태: 성과1920 내부폭/scrollWidth1732/1732, 1440은1252/1252, 운영375 결측 사유 별도행 확인. 페이지 overflow/console오류/예상 밖 요청 모두0. `TEMP/desk-target-qa-ef27fc93`. lead도 최종 성과1920 캡처 확인.

운영 경계: 모든 브라우저 API는 fixture로 대체. 실제 앱 응답/운영 데이터/실제 LLM 생성은 이번에 확인하지 않음. 봇·서버·collector 시작/재시작, control POST, 원장 변경 없음. 이번 변경으로 5페이지 전체 UIUX가 완성됐다고 판정하지 않는다.
