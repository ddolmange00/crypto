# 2026-09-11 자동매매 운영 포지션 선택 상세

대표님이 운영/분석/전략 내용을 승인하고 운영을 상단 손익, 왼쪽 6개 고정 포지션, 오른쪽 선택 진입 이유·시나리오로 지정했다. 이전 승인대기 문구는 이 지시와 DESIGN_DESK_V2 §22로 대체된다.

## 구현

- shell.html: 데스크톱 2열×3행, 내부 목록 스크롤 없이 모든 포지션 표시. 빈 자리는 유지하고 예상 밖 6개 초과도 숨기지 않는다. 심볼/방향/배율/수량/추정 진입증거금/평가손익/ROE/1·2차 진입/실제 SL·TP를 표시한다. position_id 선택·키보드·동일 심볼·청산 시 선택 전환·모바일 상세 이동 지원.
- crypto_desk.py: reader가 이미 생산하던 plan, plan_reason, plan_source, queue_state, live_tp_note가 trade API에서 유실되던 경로를 보존한다. 기존 엔진·계획 계산·주문 상태를 변경하지 않는다.
- desk_data.py trade_journal_labels: 봉인된 원래 진입 원장의 기존 전략/트리거 문장을 한국어로 설명한다. 주장과 실제 확인을 구별하며 미지 문장을 임의 번역하지 않는다. 신규 LLM 호출 없이 저장된 근거를 해석한다. 원문과 현재 긴 계획은 기본 접힘.
- 증거금은 잔량×평단÷배율의 추정값, 미실현/ROE는 수수료·펀딩 제외다. reserve_only를 가짜 2차 가격으로 만들지 않고, 실제 TP 미배치를 설계 목표로 덮지 않는다. 알려진 미배치는 '활성 TP 없음', 미확인은 별도 표시.
- 분석: 성과/전략 비교/매매 회고/거절 검토/포지션·시나리오/판단 기록으로 기존 API와 위젯 이동. 누적 결과를 운영 포지션 읽기 흐름에서 분리했다.
- 독립 검수가 발견한 실패→같은 ID 복구 시 journal pending 잔류를 취소 시 상태 초기화로 수정, 지연 응답 회귀 검증.

## 검증

- `.venv-win/Scripts/python.exe -B -X utf8 -m pytest tests/test_crypto_desk.py tests/test_desk_route_contract.py tests/test_desk_journal_route.py -o addopts='' -q`: **168 passed**. 첫 실행의 문자열 공백 계약/scrollTop 기본값 정적 검사 2건 수정 후 전체 재검증.
- `node tests/desk_briefing_harness.cjs`: **33 checks, 40 states, errors=[]**. TEMP `desk-briefing-zZTeiZ/browser.json`.
- `node tests/desk_chart_harness.mjs`: **47/47**.
- `node tests/desk_navigation_harness.cjs`: macro first paint32ms(격리 시험), tradeTabOpsFetches0, duplicateInFlightGets0, watchChartRetained=true, errors=[]. TEMP `desk-navigation-8Mcte8/navigation.json`.
- 실제 Desk1920/375: 3보유+3빈칸, BNB→SOL 선택 ID 일치, 한국어 해석, 현재/원래 원문 기본 접힘, 활성TP없음, 분석6보기, 가로넘침0·JS오류0·로컬HTTP오류0·변경요청0. TEMP `desk-ops-final-5eb44472/evidence.json`, `ops-1920.png`, `ops-detail-375.png`. 실제 브라우저의 외부 unpkg GET는 검수 격리 정책으로 차단되어 라이브러리 CDN 렌더는 해당 실검수 범위 밖(별도 차트 하니스47 통과).
- 기존 대표님 재시작 승인으로 Desk만 PID13208→53852 재시작. bot lifecycle과 설정은 변경하지 않았다. 실제 trade API 계획 필드 및 entry_reading 확인: TEMP `desk-master-detail-live-4ccpmb5u`.
- `git diff --check` exit0. 기존 dirty 변경 보존. 새 의존성/.env/stock-side/매매엔진 변경 없음.

## 역할·참고

root: 계약·API projection·테스트·최종 화면 밀도 보완·통합. test_contracts: shell/브라우저 회귀. researcher: 기존 저널 한국어 reading 보완·31개 독립 테스트. qa: 읽기 전용 실제 화면·비동기 실패 복구 반증. 채택: pending 복구·긴 현재 계획 접기. 독립 모델 검수는 이번 표시 계층 변경에서 수행하지 않았다.

impeccable, root-cause-trace, safe-probe 지침 적용. 기존 디자인과 APG 버튼 동작을 따랐으며 외부 갤러리에서 채택 가능한 상세 레퍼런스는 확인하지 못했다. 디자인 참조 판단은 DESIGN_DESK_V2 §22에 기록했다.
