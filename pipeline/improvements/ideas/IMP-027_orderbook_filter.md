# IMP-027 — Order Book Imbalance 진입 필터

> Phase: 4 | 임팩트: 🟠 High | 상태: 💡 대기

---

## 아이디어

진입 직전 Binance REST `/depth` 엔드포인트로 호가창 확인.
매수/매도 잔량 비율이 극단적이면 진입 차단 또는 방향 보정.

---

## 근거

Order Book Imbalance (OBI):
```
OBI = (bid_qty - ask_qty) / (bid_qty + ask_qty)
OBI > 0.3  → 매수 우위 (롱 유리)
OBI < -0.3 → 매도 우위 (숏 유리)
OBI ≈ 0    → 균형 (신뢰도 낮음)
```

---

## 적용 방식

### 방향 일치 필터
```python
obi = get_orderbook_imbalance(symbol, depth=20)
if signal.side == "long" and obi < -0.2:
    return None  # 호가창이 숏 우위 → 롱 진입 차단
if signal.side == "short" and obi > 0.2:
    return None  # 호가창이 롱 우위 → 숏 진입 차단
```

### 확신도 가중 방식 (대안)
```python
if obi 방향 일치: grade → A+ 상향
if obi 방향 불일치: grade → B 하향 또는 차단
```

---

## 구현 위치

- `engine/observe/scanner/binance_live_client.py`에 `get_orderbook_imbalance()` 추가
- `engine/execute/execution/executor.py` 또는 신호 필터 단계에서 호출

---

## 주의사항

- 백테스트에서는 order book 히스토리 데이터 없음 → 실전 운영에서만 검증 가능
- API 호출 추가 → scan 레이턴시 증가 (비동기 처리 필요)
- 대형 기관이 order book을 조작하는 경우 오히려 역신호

---

## 검증 방법

- Paper trading에서 OBI 필터 ON/OFF 비교 (2~4주)
- 일별 WR, PF 비교
