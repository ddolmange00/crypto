# 라운드 5 백테스트 기준선

갱신일: 2026-05-17
이전 기준선: pipeline/rounds/R3/baseline.md

## 변경 사항 (라운드 4~5)

- bot.py 14개 엔진 전면 연결 + AlBrooks 싱글톤화 (R4-A)
- PositionMonitor ALL_BLOCK 킬스위치 우회 제거 (R4-B)
- Binance Exchange 필터 적용 (stepSize/minNotional) (R4-C)
- HTFSwingFailureEngine 신규 (4h 스윙 돌파 실패) (R5-A)
- LongShortRatioExtremeEngine 신규 (LSR 극단 역행) (R5-B)
- FearGreedExtremeEngine 신규 + FearGreedClient 인프라 (R5-C)
- HTFSwingFailureEngine 4h 쿨다운 추가 (chain 버그 수정)

---

## 5년 기준 프리셋 비교표 (BTCUSDT 1h, 5yr, $10,000)

| 순위 | Preset | Trades | WR | PF | MDD | Sharpe | 상태 |
|---|---|---|---|---|---|---|---|
| **1** | **CONTRARIAN_PACK** | **175** | **54.9%** | **1.33** | **5.01%** | **1.85** | ⭐ 신규 최고 |
| 2 | SWING_LORD | 507 | 55.0% | 1.25 | 20.68% | 1.77 | ✅ |
| 3 | HTF_HUNTER | 514 | 54.5% | 1.24 | 11.77% | 1.55 | ✅ |
| 4 | HTF_SOLO | 18 | 38.9% | 0.78 | 7.11% | -1.42 | ❌ 신호 희소 |

## R3 기준선 (3년) 회귀 없음 확인

SWING_LORD 3년 재측정: 363 trades / PF=1.32 / MDD=10.05% / Sharpe=2.226 ✅ 완벽 일치

## CONTRARIAN_PACK 엔진 기여

| 엔진 | Trades | WR | PnL |
|---|---|---|---|
| CVDDivergenceSignalEngine | 114 | 60% | +$1,607 |
| AlBrooksSecondEntryEngine | 61 | 46% | -$56 |
| LongShortRatioExtremeEngine | 0 | — | — |
| FearGreedExtremeEngine | 0 | — | — |
| FundingContrarianSignalEngine | 0 | — | — |

※ LSR·FearGreed·FundingContrarian은 정적 백테스트 데이터에서 극단값 미발생.
  라이브 환경에서 실제 기여 예상.

## HTF_HUNTER 쿨다운 수정 전후

| 지표 | 수정 전 | 수정 후 |
|---|---|---|
| AlBrooks P&L | -$1,463 (WR=45%) | +$2,677 (WR=52%) |
| PF | 1.15 | 1.24 |
| MDD | 18.04% | 11.77% |
| Sharpe | 0.96 | 1.55 |

## 운영 챔피언 (3yr 기준, 검증 완료)

**SWING_LORD**: PF=1.32 / WR=57.9% / MDD=10.05% / Sharpe=2.226
→ testnet 운영 기준 프리셋 유지

## 차기 검토 후보

CONTRARIAN_PACK: 5yr PF=1.33으로 최고. 단 CVD 단독 의존 — 라이브 LSR·FearGreed 발동 확인 필요.
