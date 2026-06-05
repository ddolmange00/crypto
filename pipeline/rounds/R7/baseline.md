# 라운드 7 — 조합 매트릭스 결과 & 신 챔피언 확정

작성일: 2026-05-17
기준: BTCUSDT 1h

---

## 결론

**신 챔피언: ELLIOTT_LORD (ElliottWave + Breakdown)**
**5yr PF=1.58 / WR=57.7% / MDD=2.8% / Sharpe=2.868**

구 챔피언 SWING_LORD 대비 전 지표에서 우위:
- PF: 1.23 → 1.58 (+28%)
- MDD: 8.5% → 2.8% (67% 감소)
- Sharpe: 1.585 → 2.868 (+81%)

---

## 3yr 조합 매트릭스 상위 10 (120개 2-엔진 조합 전수 탐색)

| 순위 | 조합 | 거래 | WR | PF | MDD | Sharpe |
|---|---|---|---|---|---|---|
| 1 | MomentumBurst + ElliottWave | 127 | 59.1% | 1.84 | 2.8% | 3.721 |
| 2 | LiquidationRecover + Elliott | 120 | 59.2% | 1.83 | 2.8% | 3.746 |
| 3~6 | (기타 + ElliottWave) | ~120 | ~59.2% | 1.83 | ~2.8% | ~3.7 |
| 7 | ElliottWave + HTFSwingFailure | 126 | 57.9% | 1.72 | 3.2% | 3.381 |
| 8 | ElliottWave + CVDDivergence | 154 | 55.8% | 1.64 | 2.9% | 2.758 |
| 9 | Breakdown + ElliottWave | 138 | 57.2% | 1.63 | 2.7% | 3.029 |
| 10 | VolContraction + ElliottWave | 146 | 56.2% | 1.55 | 3.1% | 2.681 |

**발견**: 상위 10위 중 9개가 ElliottWave 포함. 3yr PF 기준 MomentumBurst+Elliott이 최강.

---

## 5yr 검증 (BTCUSDT 1h 5yr, 초기자금 $10,000)

| 조합 | 거래 | WR | PF | MDD% | Sharpe |
|---|---|---|---|---|---|
| **Elliott+Breakdown** | **201** | **57.7%** | **1.58** | **2.8%** | **2.868** |
| Momentum+Elliott | 182 | 57.1% | 1.53 | 3.2% | 2.545 |
| Elliott alone | 173 | 56.6% | 1.50 | 3.8% | 2.424 |
| Elliott+CVD | 253 | 56.1% | 1.46 | 3.4% | 2.312 |
| SWING_LORD(구챔피언) | 547 | 56.5% | 1.23 | 8.5% | 1.585 |

5yr 기준 Elliott+Breakdown이 MDD 최소(2.8%) + Sharpe 최고(2.868)로 1위.

---

## 핵심 인사이트: SWING_LORD의 Elliott 억압 문제

SWING_LORD에서 Elliott은 547건 중 28건(5%)만 선발됨 (WR=50%, 억압됨).
TrendPullback이 394건(72%) 독점 — winner-takes-all 구조의 부작용.

Elliott 단독/소수 조합에서는 WR=57%, PF=1.50~1.58.
이는 winner-takes-all 선택 경쟁에서 TrendPullback의 analysis_score가 더 높아 Elliott이 묻히는 구조.

→ 해결 방향: Elliott 전용 프리셋 운용 (TrendPullback 제외)

---

## 등록된 신규 프리셋

| 프리셋 | 구성 | 비고 |
|---|---|---|
| `ELLIOTT_LORD` | ElliottWave + Breakdown | 5yr 신 챔피언 |
| `ELLIOTT_BURST` | ElliottWave + MomentumBurst | 3yr 최강(PF=1.84) |

---

## R8 목표

3-엔진 조합 탐색: ELLIOTT_LORD 기반 + 제3 엔진 추가 효과 검증
- Elliott + Breakdown + X (14개 후보)
- Elliott + Momentum + X (14개 후보)
- 총 28개 조합
