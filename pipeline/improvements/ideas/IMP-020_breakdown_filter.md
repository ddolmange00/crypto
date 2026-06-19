# IMP-020 — Breakdown 조건 → 크로스 엔진 확신도 필터

> Phase: 2 | 임팩트: 🟠 High | 상태: 📐 설계중

---

## 아이디어

Breakdown 엔진 WR=64.3% — 이 엔진이 "YES"라고 할 때 어떤 시장 조건이 공통적인가?
그 조건을 점수화해서 Elliott나 MomentumBurst 신호의 **확신도 가중치**로 활용.

---

## 핵심 가설

Breakdown이 발화하는 시점 = 특정 기술적 조건의 조합이 갖춰진 시점.
Elliott가 발화할 때 동시에 Breakdown 조건도 50% 이상 충족된다면
→ 그 Elliott 신호는 더 강한 신호일 가능성이 높음.

---

## 분석 방법

### Step 1: Breakdown 진입 시점 공통 지표 추출
```python
# Breakdown이 신호를 낸 모든 봉에서:
# ADX, RSI, 볼린저 위치, 거래량 배수, EMA 배열 상태 기록
```

### Step 2: 로지스틱 회귀로 핵심 조건 추출
```
Y = Breakdown 발화 여부 (0/1)
X = [ADX, RSI, BB_position, volume_ratio, ema_slope]
→ 계수 높은 변수 = 핵심 조건
```

### Step 3: 확신도 점수 정의
```python
def breakdown_agreement_score(candle, indicators) -> float:
    """0~1. Breakdown 조건 충족도."""
    score = 0
    if indicators.adx > 25: score += 0.3
    if indicators.rsi < 45: score += 0.2      # 약세 RSI
    if candle.close < indicators.ema20: score += 0.3
    if candle.volume > indicators.avg_volume * 1.5: score += 0.2
    return score
```

### Step 4: Elliott/Momentum 신호 시 점수 적용
```python
if signal.engine == "Elliott" and breakdown_agreement_score() > 0.6:
    grade = "A+"  # 확신도 상향
    risk_pct = 2.0  # IMP-012 연동
elif signal.engine == "Elliott":
    grade = "A"
    risk_pct = 1.5
```

---

## 구현 위치

- `engine/observe/analysis/confluence.py`에 `breakdown_agreement_score()` 추가
- `engine/execute/execution/executor.py` 또는 시그널 생성 단계에서 점수 반영

---

## 검증 계획

1. Elliott 신호 + breakdown_score > 0.6 인 거래만 백테스트
2. 전체 Elliott 신호 백테스트와 WR/PF 비교
3. 합격: 필터링 후 WR ≥ 기존 + 5%p

---

## 기대 효과

- Elliott 신호 중 "Breakdown도 동의하는" 신호만 진입 → WR ↑
- 거래 수 일부 감소하지만 PF 개선 기대
