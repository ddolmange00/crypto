# IMP-014 — 이벤트/세션 기반 포지션 조기 청산

> Phase: 2 | 임팩트: 🟠 High | 상태: 💡 대기

---

## 아이디어

FOMC, CPI 발표 직전 또는 주말 유동성 급감 구간에서
기존 포지션을 **강제 조기 청산**해 불필요한 변동성 노출 차단.

현재 `session_risk_schedule.py`와 `event_calendar_client.py`는
**신규 진입 차단**에만 사용. 기존 포지션 관리는 미연결.

---

## 연결 포인트

### 이미 있는 인프라
- `session_risk_schedule.py` → 세션별 BLOCKED/CAUTIOUS/ALLOWED
- `event_calendar_client.py` → FOMC/CPI 날짜 + 시간
- `bot.py`의 `monitor_loop()` → 포지션 모니터링 주기 5초

### 추가 로직
```python
# monitor_loop 내에서
if is_high_risk_window(now):
    for pos in open_positions:
        if pos.unrealized_pnl > 0:  # 수익 포지션만 조기 청산
            close_position(pos, reason="event_risk_exit")
        # 손실 포지션은 trailing SL에 맡김
```

---

## 조기 청산 트리거 조건 (안)

| 조건 | 청산 여부 |
|---|---|
| FOMC 발표 30분 전 | 수익 포지션 즉시 청산 |
| CPI 발표 30분 전 | 수익 포지션 즉시 청산 |
| 금요일 23:00 KST 이후 | 수익 포지션 TP 타이트하게 조정 |
| 세션 BLOCKED 전환 | 신규 진입 차단 (기존 동작 유지) |

---

## 검증 계획

- 백테스트에 이벤트 날짜 + 30분 윈도우 → 강제 청산 시뮬레이션
- 비교: 이벤트 구간 청산 전/후 MDD 변화
- 합격: MDD ≥ 0.3%p 개선 + PF 큰 변화 없음

---

## 선행 작업

- IMP-004 DST 처리 완료 (FOMC 시간 정확도 선행)
