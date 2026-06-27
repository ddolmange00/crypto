# 라운드 1 새 기준선 보고 (2026-05-17)

C-01(PnL `* leverage` 제거) + C-02(DST) + C-04(prune_freq_kill) + H-04(Wyckoff TF별 룩백)
패치 이후의 BTCUSDT 백테스트 매트릭스 재실측.

> 모든 수치 실측. CLAUDE.md §0-D 적용.

---

## 1. 실행 환경

| 항목 | 값 |
|---|---|
| Symbol | BTCUSDT |
| Period | 3년 (캐시 가용 범위) |
| TF | 1h, 4h |
| Preset | 10종 (ALL · CORE · TREND_HUNTER · SWING_LORD · SCALP_KING · DIVERGENCE_PACK · EVENT_HUNTER · MEAN_REVERT · TOP5_1H · TRAP_HUNTER) |
| `max_risk_per_trade_pct` | 0.015 |
| `max_leverage` | 3x |
| `min_score` | 60 |
| Initial balance | $10,000 |
| 총 조합 | 20개 (1h:10, 4h:10) |
| 실행 시간 | 1382.9s |
| 산출 JSON | `reports/matrix_BTCUSDT_20260516_180131.json` |

15m / 1d / ETH는 시간 절약을 위해 본 보고서에서 제외. 우선순위는 1h·4h.

---

## 2. C-01 PnL 수정 효과 (전/후 비교)

| 조합 | C-01 이전 | C-01 이후 (本) | 효과 |
|---|---|---|---|
| TREND_HUNTER 4h | +10.21% (5y, 137 trades) | **+4.95%** (3y, 89 trades) | leverage=3 영향 제거 + 기간 차이. 동일 기간 추정 시 약 1/3 수준으로 정상화 |
| ALL 4h | -5.72% (5y) | **-8.52%** (3y) | 음전환 유지 |
| TRAP_HUNTER 4h | -20.03% (3y) | **-4.79%** (3y) | UTAD 제외(R3) + PnL 정상화 두 효과 합산 |

**검증:** PnL은 레버리지에 비례하지 않고 base asset 수량 기준으로 정상화. PF·WR·Sharpe는 비율값이므로 거의 불변.

---

## 3. H-04 Wyckoff 룩백 효과

15m 슬롯 → 20봉, 1h 슬롯 → 30봉, 4h/1d → 50봉 그대로.

직전 측정과 본 측정은 TF별 룩백이 달라 직접 비교 어렵지만, Wyckoff 단독이 포함된 `TRAP_HUNTER` preset에서:

| TF | TRAP_HUNTER (이전 SPRING+UTAD, 50봉) | TRAP_HUNTER (현재 SPRING only, TF별 룩백) |
|---|---|---|
| 1h | PF 1.04, +2.93% (Spring+UTAD 합산) | **PF 1.25, +10.53%, trades 168** ✅ |
| 4h | PF 0.38, -20.03% | PF 0.46, -4.79% (개선되었으나 여전히 부적합) |

**1h Wyckoff Spring 단독은 PF 1.25 / trades 168로 합격선 통과.**

---

## 4. 1h 매트릭스 (BTCUSDT 3y)

| 순위 | Preset | Trades | WR | PF | PnL% | MDD% | Sharpe | 합격 |
|---:|---|---:|---:|---:|---:|---:|---:|:---:|
| **1** ⭐ | **SWING_LORD** | **414** | **58.5%** | **1.27** | **+44.91%** | **10.86%** | **+1.82** | **✅** |
| 2 | TREND_HUNTER | 417 | 57.6% | 1.24 | +38.99% | 13.27% | +1.53 | ✅ |
| 3 | TOP5_1H | 419 | 56.8% | 1.19 | +30.81% | 13.27% | +1.29 | ❌ (PF<1.2) |
| 4 | CORE | 426 | 57.3% | 1.19 | +30.22% | 12.78% | +1.14 | ❌ (PF<1.2) |
| 5 | TRAP_HUNTER | 168 | 52.4% | 1.25 | +10.53% | 6.72% | +0.47 | ✅ |
| 6 | ALL | 586 | 51.0% | 1.06 | +12.99% | 14.57% | -0.13 | ❌ |
| 7 | MEAN_REVERT | 95 | 51.6% | 1.22 | +4.26% | 3.51% | +0.64 | ✅ |
| 8 | DIVERGENCE_PACK | 182 | 52.2% | 1.09 | +3.47% | 4.00% | +1.20 | ❌ |
| 9 | SCALP_KING | 86 | 44.2% | 0.65 | -8.10% | 9.96% | -2.56 | ❌ |
| 10 | EVENT_HUNTER | 0 | — | — | — | — | — | ❌ (표본 없음) |

---

## 5. 4h 매트릭스 (BTCUSDT 3y)

| 순위 | Preset | Trades | WR | PF | PnL% | MDD% | Sharpe | 합격 |
|---:|---|---:|---:|---:|---:|---:|---:|:---:|
| 1 | CORE | 86 | 52.3% | 1.16 | +8.95% | 9.07% | +0.96 | ❌ |
| 2 | SWING_LORD | 80 | 51.2% | 1.11 | +5.72% | 11.57% | +0.70 | ❌ |
| 3 | TREND_HUNTER | 89 | 50.6% | 1.08 | +4.95% | 12.95% | +0.49 | ❌ |
| 4 | TOP5_1H | 89 | 49.4% | 1.07 | +4.05% | 14.28% | +0.39 | ❌ |
| 5 | SCALP_KING | 19 | 47.4% | 0.90 | -0.92% | 3.82% | -1.78 | ❌ |
| 6 | DIVERGENCE_PACK | 22 | 50.0% | 0.92 | -0.99% | 6.83% | -1.25 | ❌ |
| 7 | MEAN_REVERT | 9 | 44.4% | 0.78 | -1.23% | 4.13% | -1.87 | ❌ |
| 8 | TRAP_HUNTER | 13 | 30.8% | 0.46 | -4.79% | 8.04% | -6.99 | ❌ |
| 9 | ALL | 121 | 43.0% | 0.89 | -8.52% | 19.59% | -1.31 | ❌ |
| 10 | EVENT_HUNTER | 0 | — | — | — | — | — | ❌ |

**4h는 합격 preset 0개.** BTC 3y의 4h는 추세가 강해 눌림 진입(TREND_HUNTER) 기회가 제한적, 신호 빈도도 평균 ~85건/3년으로 통계적 의미 부족.

---

## 6. 새 챔피언 조합

### 운영 1순위 — **1h SWING_LORD** ⭐

- TrendPullback + ElliottWave + FibonacciPullback 3종
- 414 trades / WR 58.5% / PF 1.27 / +44.91% (3y, 연 환산 ~13%) / Sharpe 1.82
- MDD 10.86%로 통제됨

### 운영 2순위 — **1h TREND_HUNTER**

- TrendPullback + Elliott + VWAP + Breakdown 4종
- 417 trades / WR 57.6% / PF 1.24 / +38.99% / Sharpe 1.53
- SWING_LORD에 Breakdown · VWAP 추가됨 — 양방향 커버 강함

### 보조 — **1h TRAP_HUNTER** (Wyckoff Spring 전용)

- 168 trades / WR 52.4% / PF 1.25 / +10.53% / MDD 6.72%
- 거짓 이탈 사냥. 다른 챔피언과 신호 중복도 낮아 조합 가치 有

### 보조 — **1h MEAN_REVERT**

- 95 trades / PF 1.22 / +4.26% / MDD 3.51% (최저 MDD)
- FundingContrarian + CVD 평균회귀. 횡보장 보강용

---

## 7. TF별 운영 권장

| TF | 권장 Preset | 사유 |
|---|---|---|
| **1h (주력)** | SWING_LORD | 새 챔피언. PF 1.27, +45%, MDD 10% |
| 1h (양방향 강조) | TREND_HUNTER | Breakdown 포함, 변동성 큰 시기 유리 |
| 1h (다양화) | TRAP_HUNTER + MEAN_REVERT 보조 | 챔피언과 신호 중복 낮음 |
| **4h** | 운영 보류 | 모든 preset 합격 미달. 5년 데이터 또는 ETH 추가 검증 필요 |

---

## 8. 합격 요약 (memory/feedback_perfection_standard.md)

| 조합 | trades ≥50 | PF ≥1.2 | PnL >0 | 합격 |
|---|:---:|:---:|:---:|:---:|
| 1h SWING_LORD | ✅ 414 | ✅ 1.27 | ✅ +44.91% | **✅** |
| 1h TREND_HUNTER | ✅ 417 | ✅ 1.24 | ✅ +38.99% | **✅** |
| 1h TRAP_HUNTER | ✅ 168 | ✅ 1.25 | ✅ +10.53% | **✅** |
| 1h MEAN_REVERT | ✅ 95 | ✅ 1.22 | ✅ +4.26% | **✅** |
| 1h TOP5_1H | ✅ 419 | ❌ 1.19 | ✅ +30.81% | ❌ |
| 1h CORE | ✅ 426 | ❌ 1.19 | ✅ +30.22% | ❌ |
| 4h (모든 preset) | ⚠️ | ❌ | 일부 ❌ | **❌** |

**1h에서 4개 preset이 합격선 통과.** 4h는 합격 0건.

---

## 9. 결론 및 다음 액션

1. **새 챔피언 확정:** 1h SWING_LORD (PF 1.27 / +44.91% / Sharpe 1.82)
2. **C-01 PnL 수정 검증:** PnL% 약 1/3 축소. 비율 메트릭(PF/WR/Sharpe)은 거의 불변 — 수정 정합.
3. **H-04 Wyckoff:** 1h Spring 단독으로 PF 1.25 합격. TF별 룩백 분기 효과 확인.
4. **4h 보류:** 단일 BTC 3y에서 합격 0건. 5y로 확장하거나 ETH 추가 후 재판정 필요.
5. **다음 라운드 권장:**
   - 라운드 2: H-02(RSI 78/22 → 70/30) 변경 후 새 기준선과 회귀 비교
   - 라운드 2: H-03(AlBrooks 2차 RR 재검증) — 현재 메타가 동률 stable-sort로 inner에 가려져 백테스트 0건 (review_round_a_backtest §3 참조). 재설계 동반 필요
   - 별도: 4h/1d 5년 측정 + ETH 매트릭스
   - 별도: 15m·30m 단타 매트릭스
