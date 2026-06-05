# IMP-041 Phase 1 — 보조 시그널 후보 매트릭스

작성일: 2026-05-18
대상: 챔피언 미포함 엔진 13개 × 3코인 (BTC/SOL/ETH) 단독 5yr 1h 백테스트

---

## 평가 기준

| 등급 | 조건 |
|---|---|
| 🏆 | PF ≥ 1.5 + 거래 ≥ 30 + Sharpe > 1 |
| ✅ | PF ≥ 1.2 + 거래 ≥ 20 + Sharpe > 0.5 |
| ⚠️ | 통과/실패 사이 |
| ❌ | PF < 1.0 또는 Sharpe < 0 |

---

## BTC (TRIPLE_CROWN = Elliott+Momentum+Breakdown)

| 엔진 | 거래 | WR | PF | MDD | Sharpe | PnL% | 평가 |
|---|---|---|---|---|---|---|---|
| TrendPullback | 597 | 55.9% | 1.18 | 9.3% | 1.085 | +20.39% | ⚠️ |
| Volatility | 73 | 42.5% | 0.66 | 5.9% | -2.458 | -5.00% | ❌ |
| Liquidation | 0 | - | - | - | - | - | N/A |
| FundingFlow | 0 | - | - | - | - | - | N/A |
| Fibonacci | 134 | 48.5% | 1.16 | 3.7% | 0.994 | +2.51% | ⚠️ |
| VWAPReclaim | 53 | 47.2% | 0.90 | 3.6% | -0.978 | -0.91% | ❌ |
| **CVDDivergence** | 156 | 50.6% | **1.59** | 2.8% | **1.857** | +15.59% | 🏆 |
| FundingContra | 0 | - | - | - | - | - | N/A |
| **WyckoffSpring** | 271 | 51.7% | 1.41 | 3.6% | 1.765 | +17.72% | ✅ |
| WyckoffUTAD | 331 | 43.2% | 0.90 | 16.8% | -0.953 | -5.82% | ❌ |
| HTFSwingFail | 18 | 38.9% | 0.80 | 2.7% | -1.556 | -1.02% | ❌ |
| LongShortExt | 0 | - | - | - | - | - | N/A |
| FearGreedExt | 0 | - | - | - | - | - | N/A |

**BTC 유망 후보 2건:** CVDDivergence (🏆), WyckoffSpring (✅)

---

## SOL (SOL_CROWN = TrendPullback+WyckoffSpring)

| 엔진 | 거래 | WR | PF | MDD | Sharpe | PnL% | 평가 |
|---|---|---|---|---|---|---|---|
| Breakdown | 26 | 15.4% | 0.19 | 8.8% | -13.958 | -8.80% | ❌ |
| Volatility | 52 | 44.2% | 0.78 | 4.3% | -1.675 | -2.87% | ❌ |
| Liquidation | 0 | - | - | - | - | - | N/A |
| FundingFlow | 0 | - | - | - | - | - | N/A |
| Fibonacci | 76 | 44.7% | 0.65 | 8.1% | -2.519 | -5.54% | ❌ |
| MomentumBurst | 11 | 45.5% | 0.91 | 1.6% | -0.691 | -0.15% | ❌ |
| ElliottWave | 114 | 43.9% | 0.85 | 8.3% | -1.017 | -4.55% | ❌ |
| **VWAPReclaim** | 35 | 62.9% | **2.22** | 1.1% | **5.738** | +5.98% | 🏆 |
| **CVDDivergence** | 161 | 50.9% | 1.36 | 6.7% | 1.697 | +12.66% | ✅ |
| FundingContra | 0 | - | - | - | - | - | N/A |
| WyckoffUTAD | 293 | 37.9% | 0.80 | 16.1% | -1.872 | -12.26% | ❌ |
| HTFSwingFail | 8 | 12.5% | 0.21 | 3.0% | -12.593 | -2.78% | ❌ |
| LongShortExt | 0 | - | - | - | - | - | N/A |
| FearGreedExt | 0 | - | - | - | - | - | N/A |

**SOL 유망 후보 2건:** VWAPReclaim (🏆 압도 PF), CVDDivergence (✅)

---

## ETH (ETH_CROWN = Elliott+WyckoffSpring)

| 엔진 | 거래 | WR | PF | MDD | Sharpe | PnL% | 평가 |
|---|---|---|---|---|---|---|---|
| TrendPullback | 679 | 53.3% | 1.11 | 14.2% | 0.597 | +15.14% | ⚠️ |
| Breakdown | 27 | 44.4% | 0.98 | 4.7% | -0.748 | -0.18% | ❌ |
| Volatility | 59 | 39.0% | 0.66 | 7.7% | -3.411 | -4.62% | ❌ |
| Liquidation | 0 | - | - | - | - | - | N/A |
| FundingFlow | 0 | - | - | - | - | - | N/A |
| Fibonacci | 85 | 40.0% | 0.69 | 8.2% | -2.075 | -5.07% | ❌ |
| MomentumBurst | 11 | 27.3% | 0.26 | 1.8% | -8.433 | -1.76% | ❌ |
| VWAPReclaim | 22 | 40.9% | 0.85 | 2.7% | -2.458 | -0.67% | ❌ |
| CVDDivergence | 113 | 40.7% | 1.04 | 6.9% | 0.555 | +1.13% | ⚠️ |
| FundingContra | 0 | - | - | - | - | - | N/A |
| WyckoffUTAD | 348 | 42.8% | 0.85 | 17.0% | -0.965 | -9.85% | ❌ |
| HTFSwingFail | 10 | 30.0% | 0.37 | 2.2% | -7.443 | -2.24% | ❌ |
| LongShortExt | 0 | - | - | - | - | - | N/A |
| FearGreedExt | 0 | - | - | - | - | - | N/A |

**ETH 유망 후보: 0건** (단독으로는 모두 부적합)

---

## 핵심 인사이트

1. **챔피언 선정 합리적** — 챔피언 외 엔진 대부분 부진, 챔피언이 진짜 alpha 보유 확인.

2. **CVDDivergence가 BTC+SOL 둘 다 유망 1순위.** 그러나 IMP-005 (WS CVD) 활성화 5/25 예정과 일정 충돌. OHLCV CVD vs WS CVD 시점 결정 필요.

3. **WyckoffSpring 단독 BTC 양호 (PF 1.41).** ETH/SOL은 이미 챔피언 포함이라 BTC만 추가 가능.

4. **TrendPullback BTC** (PF 1.18, 597거래): 단독 약하나 빈도 매우 높음. Grade A+ 이상 필터 결합 시 잠재 가치 있음.

5. **ETH 단독 후보 0건** — ETH는 Phase 2에서 보조 콤보 직접 탐색 필요 (예: CVDDivergence + WyckoffSpring, VWAPReclaim + WyckoffSpring).

6. **죽은 엔진 4종** (Liquidation, FundingFlow, FundingContra, LongShortExt, FearGreedExt) — BTC/SOL/ETH 모두 0건. IMP-008과 동일 결과.

---

## Phase 2 진입 후보 (총괄 결정 후 확정)

### BTC
1. TRIPLE_CROWN + CVDDivergence (1순위)
2. TRIPLE_CROWN + WyckoffSpring (2순위)

### SOL
1. SOL_CROWN + VWAPReclaim (1순위, PF 압도)
2. SOL_CROWN + CVDDivergence (2순위, 거래 빈도)

### ETH (직접 콤보 탐색 필요)
1. CVDDivergence + WyckoffSpring
2. VWAPReclaim + WyckoffSpring
3. TrendPullback + WyckoffSpring + ElliottWave
4. CVDDivergence + ElliottWave

---

## Phase 2 작업 계획

1. 각 보조 후보 + 챔피언 조합 5yr 1h 백테스트
2. 메인 챔피언 PF 침해 ≤ 5% 검증 (총괄 의무)
3. 거래 빈도 +30% 검증 (대표 의도)
4. Walk-Forward 3-bucket 모두 양수 Sharpe (총괄 의무)
5. 통과 후보 → SOL_CROWN_PLUS / ETH_CROWN_PLUS 같은 신규 프리셋 등록

---

## 결정 대기

신총괄에게 후속 보고 (Phase 2 진입 승인):
- CVD 일정 충돌 해결 (옵션 1 vs 2)
- ETH 처리 방향
- Phase 2 진행 후보 선정
