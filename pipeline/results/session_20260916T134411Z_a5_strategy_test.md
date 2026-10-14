# 기존 A5 전략 단일 연구 리플레이

판정: 실행 완료 / NO_TRADES / 수익성 INCONCLUSIVE. 최종 OOS 검증 아님.
- run_id: replay-f6d5f40b78c784f7
- 전략: A5_htf_day_pullback; 기존 a5-htf-day-pullback-strategy 번들 그대로.
- 평가: BTCUSDT 2026-07-29 UTC, 첫 판단 00:05 → 2026-07-30 00:00.
- 입력: 기존 Binance BTC 데이터의 2026-05-01~07-30 복사본. 1,186개 파일 해시 대조, 행 변환/보간 없음.
- 관리: playbook_only; +1R에서 30% 부분익절, +2R에서 본절 이동 선언. 진입 0으로 실제 발동은 미검증.
- 파라미터 오버라이드/강제 ACTIVE 전환 없음.
- 실측: 289좌표, 롱/숏 관측 578, 후보 0, 시나리오 0, 리스크 평가 0, 진입/추가/종결/잔존 포지션 모두 0.
- 모의자금 10,000→10,000; 손익/수수료/펀딩 0, 승률 null. 무거래를 안정성으로 해석하지 않는다.
- 보류 주요 사유: regime_not_allowed 360, missing_required_evidence 218. no_usable_detection 191은 중첩 태그.
- 최종 실행: 442.88초, exit 0, 측정 최대 프로세스 트리 RSS 218.18 MiB.
- 한계: openInterestHist 미지원 289회; 시장 기준 구조/비교대상 부족 및 일부 요구 이력 미서빙 경고. 이것들이 무거래 전체의 단독 원인임을 증명한 것은 아님.
- 체결 MODELED; exchangeInfo는 평가 종료보다 17일 뒤 스냅샷의 근사. 실전 성과 확증 아님.
- 선행 시도 1: Windows 내부 socketpair까지 통신 차단해 시작 실패. 로그 보존.
- 선행 시도 2: ETH 짧은 데이터 입력 한계 확인 후 318스캔에 중단. 7일 완주 아님.
- 선행 시도 3: BTC 5년 자료 준비 중 host memory guard로 432.31초에 중단. 완성 보고서 없음.
- 선행 실패를 숨기거나 새 OOS로 재분류하지 않음. 최종 완료 시도는 별도 btc_qualified_day/.
- 런타임 소스 전후 SHA256: 8475f609e5819b7b5e03487b73a7494d5cb2550e9681ad1bf4d3f92fc1b4f330
- 최종 report.json SHA256: 59f5a8173a9e7df19646681d19f537ff9f075d3929b534a1972008d8613d61c3
- 기존 보호 파일 해시 및 tracked/staged diff 변경 없음. 커밋/푸시/실거래/최종 OOS 실행 없음.
- 최종 전용 연구 원장: trial 1, holdout access 0. 종료 후 이 작업의 시험 프로세스 잔존 0.
- 증거: session_20260916T134411Z_a5_strategy_test/summary.json 및 각 시도별 로그·원장·report.json.

다음 진단 대상: 새로운 전략/임계값 탐색이 아니라 A5 필수 증거 미충족과 시장 입력 적합성. 이번 결과만으로 전략 폐기·승격하지 않는다.
