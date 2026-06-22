"""engine/manage/monitor — 전략-건강(strategy-health) 안전 모니터.

⚠️ 네이밍 경계(W5, 2026-06-22 R6 명시): 이 패키지(`manage/monitor`)는 *전략 성과 건강*을
감시하는 **권고전용 STOP 모니터**다 — `preset_safety.py`(30일 Sharpe<1.0 OR 7일 누적손실<-3%
→ STOP 권고; 로그+텔레그램만, 자동 .env/주문/SL/kill 변경 0). **포지션 생애주기 관리(진입후
SL/TP/트레일/승격/청산)는 `manage/manage/`(position_monitor.py 등)** 가 담당 — 별개 관심사다.

현 소비자 = `scripts/check_preset_safety.py`(CLI) + 테스트. 봇 런타임(monitor_loop) 일일 1회
호출 통합은 *관측-안전 후속*(should_run_daily 패턴 = data_rollup_loop 동형) — 봇 ON 시 가치,
현재 OFF 라 보류(STAGE1_REMAINING_PLAN R6 참조).
"""
