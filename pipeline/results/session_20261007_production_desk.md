# Production Crypto Trading Desk

상태: 진행 중. 대표님 GOAL에 따라 기존 native Rust/Svelte 경로를 보존해 운영 데스크를 완성한다. 운영 상태 변경·새 의존성 설치·커밋 없음.

## 조사 근거

- 구현 정본: ARCHITECTURE §1/§4, STRATEGY, PLAN 및 ui/desk/SCREENS.md. Arm A는 유지보수/역사 비교 경로이므로 native 현황과 혼합하지 않는다.
- 생산자: runtime 공개 수신 → 단일 Kernel → scenario/campaign/shadow → ledger → kernel/projection 및 projection/observation → Arrow readmodel → crypto-surface GET/WS → desk.worker → Svelte.
- 재사용: 12개 축·Arrow 스키마 생성·WS 세대 델타/재연결·정확 decimal formatter·기존 Lightweight Charts·context/달력/분류 원문·operator/activation 영수증·원장 핀.
- UI 연결 공백: 주요 메뉴 8개에 전략 화면 부재, 브리핑에 자본/봇 요약 분산, 상세가 중앙 modal, 많은 금액/사유/상태가 원본 표만 노출, 고정 dark 차트, 필터/시간별 기록 탐색 부족.
- 실제 9113 API 확인: native 12개 축 응답, assets 5,627행(200봉/TF 상한), capital equity 및 closed accounting, health active package 2개, whynot LATE_BARS_NO_ENTRY 누계. 이 수치는 조사 순간 값이며 현재 상태로 고정하지 않는다.
- ctl 읽기 전용 확인: native 프로세스 실행 관측. durable authority 검증은 미확인이라고 반환했으므로 프로세스 존재로 권한/건강을 대체하지 않는다.
- 실제 미게시/보존 범위: replay NO_REPLAY_RESULT_PUBLISHED; 원천별 missing 컨텍스트; campaign history 종류별 마지막 200건·전체 관리/종료체결 미보존; assets 차트는 수주 전체 이력이 아니다. 원장 자체의 부재 주장은 하지 않는다.

## 변경·검증

진행 중. 완료한 검증과 정리 용량은 작업 종료 시 기록한다.
