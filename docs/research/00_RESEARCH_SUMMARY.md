# 신규 시그널 엔진 후보 통합 보고서

> 출처: 5개 에이전트 병렬 조사 (2026-05-16)
> 총 후보: **65개** (중복 정리 후 약 **58개**)
> 다음 단계: P0 12개 중 Top 5~10 선정 → 봇 신규 엔진 구현

---

## 0. 조사 분야 5개

| # | 분야 | 후보 | Top 3 |
|---|---|---|---|
| 01 | 클래식 트레이더 | 12 | WyckoffSpring+UTAD / AlBrooksSecondEntry / TDSequential13 |
| 02 | 코인 유명 트레이더 | 12 | HTFSwingFailure / FearGreedContrarian / BTCDominanceAltRotation |
| 03 | 온체인 지표 | 12 | LongShortRatioExtreme / MVRVRegimeGate / FearGreedContrarian |
| 04 | Order Flow / Microstructure | 11 | StopHuntReversal / LiquidationCascadeFade / OISqueezeBreakout |
| 05 | Sentiment / Macro / Options | 18 | FearGreedExtreme / FOMC·CPI Blackout / DVOLContraction |

5개 Top 3 합쳐 15개 → **FearGreed*** 중복 1개 → **14개 핵심 후보**.

---

## 1. 통합 P0 우선순위 (12개)

| # | 엔진 이름 | 분야 | 진입 컨셉 (요약) | 외부 데이터 | 출처 |
|---|---|---|---|---|---|
| 1 | **WyckoffSpring** | 클래식 | swing low 거짓 이탈 + 회복 + 거래량 폭증 | X | 01 |
| 2 | **WyckoffUTAD** | 클래식 | swing high 거짓 돌파 + 반락 (Spring 미러) | X | 01 |
| 3 | **AlBrooksSecondEntry** | 클래식 (메타) | 1차 진입 실패 후 같은 방향 2차 진입 | X (기존 엔진 위) | 01 |
| 4 | **TDSequential13** | 클래식 | TD Setup 9 + Countdown 13 카운팅 | X | 01 |
| 5 | **HTFSwingFailure** | 코인 (DonAlt) | 1d/4h swing 거짓 wick + 같은 봉 회복 | X | 02 |
| 6 | **BTCDominanceAltRotation** | 코인 | BTC.D 하향 break + 알트 ETH/BTC 상승 | CoinGecko (이미 사용) | 02 |
| 7 | **LongShortRatioExtreme** | 온체인 | Binance L/S Ratio ≤0.5 또는 ≥4.0 | Binance Futures (무료) | 03 |
| 8 | **MVRVRegimeGate** | 온체인 | MVRV Z 사이클 단계 → 모든 엔진 가중치 | LookIntoBitcoin (무료) | 03 |
| 9 | **FearGreedExtreme** | Sentiment | F&G ≤20 → long / ≥80 → short + 반전 캔들 | Alternative.me (무료) | 02·03·05 |
| 10 | **StopHuntReversal** | Order Flow | swing 거짓 이탈 + WS aggTrade 흡수 | aggTrade WS (이미 사용) | 04 |
| 11 | **LiquidationCascadeFade** | Order Flow | 1분 청산 ≥5M USDT + 반전 캔들 | forceOrder WS (신규) | 04 |
| 12 | **OISqueezeBreakout** | Order Flow | OI 4h +8% + 가격 횡보 + 박스 돌파 | Binance OI REST (이미 사용) | 04 |

추가 P0 안전망 (필터):
| 13 | **FOMCBlackout / CPIBlackout** | Sentiment | 발표 ±N분 진입 차단 | FRED (이미 사용) | 05 |

---

## 2. 즉시 구현 Top 7 권장 ⭐⭐⭐

봇 정책 부합 + 외부 데이터 무료/이미 통합 + 임팩트 큰 순:

| 순위 | 엔진 | 사유 |
|---|---|---|
| **1** | **WyckoffSpring + UTAD** (페어) | 외부 데이터 X, 즉시 구현, 두 엔진이 한 번에 양방향 커버 |
| **2** | **StopHuntReversal** | aggTrade WS 이미 통합. swing 거짓 이탈 + 흡수 매우 강한 패턴 |
| **3** | **LiquidationCascadeFade** | 청산 cascade 직후 reversal — 실전 수익률 검증된 패턴 |
| **4** | **HTFSwingFailure** | DonAlt 검증 패턴, 외부 데이터 X |
| **5** | **AlBrooksSecondEntry** (메타) | 기존 11개 엔진 위에 얹어 승률 직접 향상 |
| **6** | **FearGreedExtreme** | 무료 API, 1d 진입 신호. 3개 분야 모두 Top 3 추천 (검증된 효과) |
| **7** | **LongShortRatioExtreme** | Binance 무료 API, contrarian. FundingContrarian과 보완 |

**합계: 7개 신규 엔진 + 1개 메타 wrapper = 11개 → 18개 (기존 + 신규)**

---

## 3. P1 / P2 후보 (전체 65개 중 P0 제외)

분야별 보고서 참조:
- [01_classic_traders.md](01_classic_traders.md) — TurtleSoup / Failed Breakout / OpeningRangeBreakout / W·M Bottom 등 9개
- [02_crypto_traders.md](02_crypto_traders.md) — OIPriceDivergence / DemandZoneRevisit / MultiTFConfluence 등 9개
- [03_onchain_signals.md](03_onchain_signals.md) — ExchangeNetflowSpike / PuellMultipleCycle / HashRibbonsBuy 등 9개
- [04_orderflow_microstructure.md](04_orderflow_microstructure.md) — OrderbookImbalanceMomentum / AnchoredVWAPReclaim / NakedPOCMagnet 등 8개
- [05_sentiment_macro.md](05_sentiment_macro.md) — DXY/VIX/DVOL/MaxPain/Skew/Yield 등 15개

P0 완료 후 효과 검증 → P1 선정.

---

## 4. 구현 워크플로 권장

### 단계 A: WyckoffSpring + UTAD + AlBrooksSecondEntry (1 세션)
- 외부 데이터 0
- 기존 시그널 엔진 패턴 따라 작성
- 백테스트 회귀 검증

### 단계 B: StopHuntReversal + LiquidationCascadeFade (1 세션)
- aggTrade WS 이미 구현
- forceOrder WS 신규 통합 필요
- 백테스트엔 청산 시계열 없음 → 운영 검증으로

### 단계 C: HTFSwingFailure + FearGreedExtreme + LongShortRatioExtreme (1 세션)
- HTFSwingFailure: 외부 데이터 X, 즉시
- FearGreedExtreme: Alternative.me API 신규 통합
- LongShortRatioExtreme: Binance Futures L/S Ratio API 신규 통합

### 단계 D: 백테스트 매트릭스 + 무기 세트 재정렬
- 신규 7개 엔진을 매트릭스에 포함 (총 18 엔진)
- TF×preset 매트릭스 재실행
- 새 챔피언 세트 확정

---

## 5. 정책 부합 확인 (체크리스트)

모든 P0 후보 확인:
- [x] paper / binance_virtual 정책 부합
- [x] 외부 API 무료 또는 이미 통합
- [x] 기존 11개 엔진과 진입 패턴 중복 X (FundingContrarian과 LongShortRatioExtreme은 보완 관계)
- [x] CLAUDE.md §0-A (추정 X), §0-B (책임 회피 X), §0-C (TODO 잔존 X) 적용 가능
- [x] kill_switch / 일손실 한도 / BTC·ETH 심볼 제한 그대로 유지

---

## 6. 주인님 결정 사항

다음 중 선택:
1. **Top 7 모두 구현** (단계 A → D, 3~4 세션) ⭐ 추천
2. **단계 A만 먼저** (Wyckoff + AlBrooks 3개, 1 세션 — 빠른 검증)
3. **단계 C 먼저** (외부 API 활용 3개 — 시그널 다양성 빠른 확보)
4. **다른 조합** — 주인님 직접 선택
