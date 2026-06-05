# 라운드 8 — 3-엔진 탐색 결과 & 신 챔피언 확정

작성일: 2026-05-17
기준: BTCUSDT 1h 5yr

---

## 결론

**신 챔피언: TRIPLE_CROWN (Elliott + Momentum + Breakdown)**
**PF=1.61 / WR=58.1% / MDD=2.8% / Sharpe=2.961**

R7 2-엔진 챔피언(ELLIOTT_LORD, PF=1.58) 대비 소폭 개선.
MomentumBurst가 유일하게 추가 가치를 창출하는 제3 엔진으로 확인됨.

---

## 전체 순위 (27개 3-엔진 조합, BTCUSDT 1h 5yr)

| 순위 | 조합 | 거래 | WR | PF | MDD | Sharpe | 비고 |
|---|---|---|---|---|---|---|---|
| **1** | **Elliott + Momentum + Breakdown** | **210** | **58.1%** | **1.61** | **2.8%** | **2.961** | **신 챔피언** |
| 2~6 | Elliott + Breakdown + (5종) | 201 | 57.7% | 1.58 | 2.8% | 2.868 | 기준선과 동일 |
| 7~11 | Elliott + Momentum + (5종) | 182 | 57.1% | 1.53 | 3.2% | 2.545 | 기준선 B와 동일 |
| 12 | Elliott + Breakdown + CVD | 281 | 56.9% | 1.53 | 2.5% | 2.644 | CVD 추가 신호 but PF↓ |
| 13 | Elliott + Breakdown + HTF | 208 | 56.2% | 1.48 | 2.7% | 2.471 | HTF 추가 신호 but PF↓ |

---

## 핵심 인사이트

### 1. 유효한 제3 엔진은 MomentumBurst 하나뿐
- 2~6위는 기준선과 **완전히 동일한 수치** → 해당 엔진들이 5년 동안 추가 신호를 전혀 내지 못함
- LiquidationRecover, FundingFlow, FundingContrarian, FearGreed, LongShortExtreme = winner-takes-all 경쟁에서 100% 패배 또는 발화 조건 미달

### 2. CVD 추가 시 오히려 손해
- 거래 +80건이나 WR이 57.7% → 56.9%로 하락
- CVD 신호 품질이 Elliott/Breakdown보다 낮아 전체 PF를 끌어내림

### 3. MomentumBurst의 기여
- 거래 +9건 (201→210), PF +0.03, Sharpe +0.09
- 소규모지만 일관된 향상 — 모멘텀 돌파 구간에서 Elliott이 미처 포착 못한 신호 보완

---

## 프리셋 히스토리 (PF 기준)

| 프리셋 | 구성 | PF | MDD | Sharpe | 등록 라운드 |
|---|---|---|---|---|---|
| SWING_LORD (구 챔피언) | Trend+Elliott+Fib | 1.23 | 8.5% | 1.585 | R3 |
| ELLIOTT_LORD | Elliott+Breakdown | 1.58 | 2.8% | 2.868 | R7 |
| ELLIOTT_BURST | Elliott+Momentum | 1.53 | 3.2% | 2.545 | R7 |
| **TRIPLE_CROWN** | **Elliott+Momentum+Breakdown** | **1.61** | **2.8%** | **2.961** | **R8** |

---

## R9 방향 (우선순위 순)

1. **멀티심볼 검증**: TRIPLE_CROWN을 ETHUSDT에서 검증 (운용 확장 근거)
2. **연간 성과 분해**: 2020~2024 연도별 PF 분포 (오버피팅 배제)
3. **멀티TF 검증**: 4h Elliott 성과 (파동 이론 본래 TF)
4. **Walk-Forward OOS**: 2020-2023 학습, 2024 OOS 검증
