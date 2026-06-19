# IMP-013 — 진입 확인봉 대기 옵션

> Phase: 2 | 임팩트: 🟠 High | 상태: 💡 대기

---

## 아이디어

신호 발생 봉에 즉시 진입하지 않고, **다음 봉이 신호 방향으로 마감하면** 진입.
"확인봉"이 오탐을 걸러내는 역할.

---

## 트레이드오프

| 항목 | 즉시 진입 | 확인봉 대기 |
|---|---|---|
| 진입 가격 | 유리 (신호 봉 close 근처) | 불리 (다음 봉 open) |
| 오탐 거래 | 많음 | 적음 |
| WR | 낮음 | 높음 (예상) |
| 거래 수 | 많음 | 적음 |
| PF | ? | ? |

실제 개선 여부는 백테스트만이 판단 가능.

---

## 검증 계획

```python
# simulator.py에 confirmation_candles: int = 0 파라미터 추가
# 0 = 즉시 진입 (현행)
# 1 = 다음 봉 방향 확인 후 진입
# 2 = 2봉 연속 확인 후 진입

# 비교:
# TRIPLE_CROWN, confirmation=0 (기준선)
# TRIPLE_CROWN, confirmation=1
# TRIPLE_CROWN, confirmation=2
```

---

## 구현 포인트

- `engine/infra/backtest/simulator.py`의 진입 로직에 delay 옵션 추가
- 실시간 봇(`bot.py`)에서는 scan_interval이 이미 30초 → 봉 마감 확인 가능

---

## 선행 작업

- Phase 1 코드 검수 완료 후 simulator.py 수정
