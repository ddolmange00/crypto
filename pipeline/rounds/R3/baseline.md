# 라운드 3 백테스트 기준선 (신규 확정)

갱신일: 2026-05-17
이전 기준선: pipeline/rounds/R1/baseline.md

## 변경 사항 (라운드 2~3)

- AlBrooks 2차 진입 엔진 수정 (stable sort 동점 버그 해결 + 윈도우 10→20봉)
- AlBrooks Grade C 가드 추가 (inner signal score < 60이면 차단)
- TrendPullbackSignalEngine RSI 필터 78 → 70 (H-02 승인)
- BreakdownSignalEngine RSI 숏 필터 22 유지 (회귀 확인, 보류 결정)

---

## 확정 백테스트 기준선 (BTCUSDT 1h, 3년, 초기 $10,000)

| 순위 | Preset | Trades | WR | PF | PnL% (3y) | MDD% | Sharpe | 상태 |
|---|---|---|---|---|---|---|---|---|
| **1 ⭐** | **SWING_LORD** | **363** | **57.9%** | **1.32** | **+48.06%** | **10.05%** | **2.226** | **챔피언** |
| 2 | TREND_HUNTER | 376 | 56.6% | 1.25 | +38.34% | 11.46% | 1.789 | ✅ |
| 3 | TRAP_HUNTER | 168 | 52.4% | 1.25 | +10.52% | 6.72% | 0.471 | ✅ |
| 4 | MEAN_REVERT | 95 | 51.6% | 1.21 | +4.26% | 3.51% | 0.644 | ✅ |

## 엔진별 기여 (SWING_LORD 기준)

| 엔진 | Trades | WR | PnL |
|---|---|---|---|
| AlBrooksSecondEntryEngine | 188 | 61% | +$4,427 |
| TrendPullbackSignalEngine | 155 | 56% | +$560 |
| FibonacciPullbackSignalEngine | 12 | 58% | +$67 |
| ElliottWaveSignalEngine | 8 | 25% | -$248 |

## 구 기준선 대비 변화 (SWING_LORD)

| 지표 | R1 기준선 | R3 신규 기준선 | 변화 |
|---|---|---|---|
| Trades | 414 | 363 | -51 (-12.3%) |
| WR | 58.5% | 57.9% | -0.6%p |
| PF | 1.27 | **1.32** | **+0.05 ↑** |
| PnL% | +44.91% | **+48.06%** | **+3.15%p ↑** |
| MDD | 10.86% | **10.05%** | **-0.81%p ↑** |
| Sharpe | 1.82 | **2.226** | **+22.3% ↑** |

**KPI 목표 달성 현황 (SWING_LORD)**:
- PF ≥ 1.3: ✅ 1.32 (달성)
- WR ≥ 50%: ✅ 57.9%
- MDD ≤ 15%: ✅ 10.05%
- Sharpe ≥ 1.5: ✅ 2.226

**전 지표 KPI 달성 완료.**

## 4h 운영 상태

보류 유지 — 별도 검증 필요.
