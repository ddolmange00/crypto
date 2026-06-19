# 클래식 트레이더 매매법 조사 (2026-05-16)

> 목적: CRYPTO_PROJECT 봇에 추가할 신규 시그널 엔진 후보 발굴
> 현재 11개 엔진(TrendPullback / Breakdown / VolatilityContraction / LiquidationRecover /
> FundingFlow / FibonacciPullback / MomentumBurst / ElliottWave / VWAPReclaim /
> CVDDivergence / FundingContrarian)과 패턴 중복 회피 검증 완료.

---

## 1. 인물별 핵심 매매법 요약

### 1-1. Richard Wyckoff — Accumulation / Distribution Schematic

| 항목 | 내용 |
|---|---|
| **Spring (Schematic #2, Accumulation Phase C)** | TR(Trading Range) 지지선 하향 거짓 이탈 → TR 내부로 복귀. Bag-holder 청산 트리거. |
| **진입 룰** | (1) 직전 N봉(20~50) swing low 이탈 (2) 같은 봉 또는 1~2봉 내 종가가 swing low 위로 복귀 (3) 이탈 봉 거래량 ≥ 평균×1.5 (4) 복귀 봉 거래량은 평균↓ (supply dry-up) |
| **Test (확정 진입)** | Spring 후 저거래량으로 swing low를 재방문하지만 이탈하지 않는 봉 → 진입 |
| **SL** | Spring 저점 - ATR(14)×0.3 |
| **TP** | TR 상단 (1.5~2R) / TR 상단 돌파 시 measured move(TR 폭) |
| **UTAD (Distribution Phase C)** | 위 미러. swing high 거짓 돌파 후 TR 복귀. 숏 진입. |
| **출처** | [Wyckoff Analytics](https://www.wyckoffanalytics.com/wyckoff-method/), [StockCharts ChartSchool](https://chartschool.stockcharts.com/table-of-contents/market-analysis/wyckoff-analysis-articles/the-wyckoff-method-a-tutorial), [PriceActionNinja](https://priceactionninja.com/decoding-wyckoff-schematics-the-ultimate-cheat-sheet/) |

### 1-2. Mark Douglas — Trading in the Zone (룰 부분만 추출)

| 항목 | 내용 |
|---|---|
| 핵심 명제 | 트레이딩은 80% 심리 + 20% 메커닉. 엣지는 단일 트레이드가 아닌 표본의 확률로 정의. |
| Mechanical System | 진입·청산·SL·TP 전부 판단 여지 없이 정량화. "if/then" 룰만 존재. |
| 카지노 분석 | 단일 핸드 결과 무관. 룰의 누적 기대값만 추구. |
| **봇 적용성** | **새 엔진보다는 "엔진 평가/필터링 메타룰"로 사용** — 각 엔진의 표본 ≥ N 이후만 활성 / 표본 부족 엔진은 paper 격리. |
| **출처** | [Mind Math Money](https://www.mindmathmoney.com/articles/the-psychology-of-trading-why-traders-lose-money-mark-douglass-insights), [Flicker Trading - Edge Like Casino](https://flickertrading.com/trading-an-edge-like-a-casino/) |

### 1-3. Al Brooks — Price Action

| 패턴 | 진입 룰 |
|---|---|
| **Second Entry** | 첫 번째 시그널이 실패한 직후 동일 방향 두 번째 시그널 발생 → 진입 확률 ↑. (1st failure → 2nd success) |
| **Breakout Pullback (BP)** | 강한 돌파 후 1~5봉 짧은 눌림 → 직전 돌파 봉 high(low) 재돌파 시 진입 |
| **Failed Breakout → Failed Failure** | 돌파 → 반전봉 → 반대로 이탈 → 다시 원래 방향 회복 시 진입 (트랩의 트랩) |
| **출처** | [Brooks Trading Course](https://www.brookstradingcourse.com/trade-price-action/), [Trasignal AL Brooks](https://trasignal.com/blog/forex/price-action-trends-by-al-brooks/), [Brooks Support Forum - Failed Failure](https://www.brookstradingcourse.com/support-forum/general-trading-discussion/failed-failur/) |

### 1-4. Tom DeMark — TD Sequential

| 단계 | 룰 |
|---|---|
| **Buy Setup (9 count)** | 9연속 봉이 4봉 전 종가보다 낮은 종가 |
| **Sell Setup (9 count)** | 9연속 봉이 4봉 전 종가보다 높은 종가 |
| **Perfected Setup** | 8 또는 9 봉의 low/high가 6·7 봉의 low/high를 초과 |
| **Buy Countdown (13)** | Setup 완성 후, 종가가 2봉 전 low보다 낮은 봉 13개 누적 (비연속 가능). 13봉의 low ≤ 8봉의 close 추가 조건 |
| **진입** | 13 completion 봉 + 다음 봉 종가 반전 확인 |
| **SL** | 13 봉의 low(buy) / high(sell) - ATR×0.5 |
| **Risk Level** | 13 봉 이전 9봉 구간 최저(최고) |
| **출처** | [DeMARK Analytics 9-13](https://demark.com/9-13/), [DeMARK Sequential](https://demark.com/sequential-indicator/), [LiteFinance TD Sequential](https://www.litefinance.org/blog/for-professionals/technical-analysis-tool-by-tom-demark-td-sequential/) |

### 1-5. Linda Raschke — Street Smarts

| 패턴 | 진입 룰 |
|---|---|
| **Turtle Soup (long)** | (1) 20봉 신저가 발생 (2) 직전 20봉 저점은 ≥ 3봉 이전에 발생 (3) 신저가 종가가 이전 20봉 저점 ≤ (4) 다음 봉에 이전 20봉 저점 재돌파 → long |
| **Turtle Soup (short)** | 위 미러 (20봉 신고가) |
| **Holy Grail** | (1) 14-period ADX > 30 (강추세) (2) 가격이 20 EMA로 되돌림 (3) 트리거봉의 high(uptrend) 돌파 시 진입 |
| **Anti pattern** | 단기 카운터트렌드. Stoch fast/slow 같은 방향 후 분리 시 진입 |
| **출처** | [TradersMastermind Holy Grail](https://tradersmastermind.com/linda-raschke-trading-strategy/), [OxfordStrat Turtle Soup](https://oxfordstrat.com/trading-strategies/turtle-soup-plus-1/), [Trading Literacy 5 Patterns](https://tradingliteracy.com/linda-raschke-5-trading-patterns/) |

### 1-6. John Bollinger — Bollinger Bands

| 패턴 | 룰 |
|---|---|
| **Walking the Band** | 강추세 시 가격이 상단(하단) BB를 따라 이동. 상단 태깅 자체는 매도 시그널 아님. |
| **W-Bottom** | 두 번의 저점 형성. 두 번째 저점이 가격은 1차보다 낮으나 BB 하단 안쪽(저점이 BB 하단 위) → 매수 |
| **M-Top** | 미러. 2차 고점이 가격은 1차보다 높으나 BB 상단 안쪽 → 매도 |
| **%b** | (Close - LowerBB) / (UpperBB - LowerBB). %b 다이버전스로 약화 감지 |
| **봇 중복 검사** | 우리 VolatilityContraction은 "BB 스퀴즈 분출"임. W-Bottom/M-Top은 별개 패턴 (분출 X, 더블 바텀과 BB 결합) → **신규 후보 가능** |
| **출처** | [Bollinger Bands 22 Rules](https://www.bollingerbands.com/bollinger-band-rules), [StockCharts %b](https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-indicators/b-indicator) |

### 1-7. Larry Williams — Williams %R, COT, Seasonality

| 항목 | 룰 |
|---|---|
| **Williams %R (14)** | 0 ~ -100. -80 이하 oversold, -20 이상 overbought |
| **진입** | %R이 -80 → -50 위로 상향 돌파 시 long. -20 → -50 아래로 하향 돌파 시 short |
| **다이버전스** | 가격 신저가지만 %R 신저가 X → bullish divergence |
| **COT** | 비상업(투기) 극단 long + 상업 극단 short → 천장 임박. 코인은 직접 COT 없으나 **펀딩비/OI/롱숏비율로 proxy** 가능 → 단, 우리 FundingContrarian이 이미 커버 → 중복 |
| **출처** | [WilliamsPercentR Lesson3](http://williamspercentr.com/lesson3), [QuantifiedStrategies - Larry Williams](https://www.quantifiedstrategies.com/larry-williams-trading-strategies/) |

### 1-8. Charles Dow — Dow Theory (보완 룰)

| 룰 | 봇 적용 가능 룰 |
|---|---|
| **Confirmation between indices** | 코인 도메인: BTC + ETH (또는 BTC + Total3) 동시 HH/LL 확인. 한쪽만 신고/신저 시 divergence 경고 |
| **Volume confirms trend** | 추세 방향 봉의 거래량 > 반대 방향 봉의 거래량 (X봉 누적 비교) |
| **Three phases** | Accumulation(저거래 횡보) → Public participation(거래 폭증 추세) → Distribution(고점 횡보) |
| **출처** | [Zerodha Varsity Dow](https://zerodha.com/varsity/chapter/dow-theory-part-1/), [StockCharts Dow Theory](https://chartschool.stockcharts.com/table-of-contents/market-analysis/dow-theory) |

### 1-9. 보너스: 3-Bar Reversal & Opening Range Breakout

| 패턴 | 룰 |
|---|---|
| **3-Bar Reversal** | (1) 봉1: 추세 방향 (2) 봉2: 반대 방향 강한 봉 (3) 봉3: 봉1·봉2의 high(low) 돌파 종가 → 진입. SL: 봉2 low(high) |
| **Opening Range Breakout (ORB)** | 세션 시작 후 첫 15~30분의 high/low 기록. 그 후 full candle close가 ORH/ORL 돌파 + RVOL ≥ 1.5 시 진입. SL: 반대편. **코인 도메인 변환** — Binance/CME 갭 또는 KST 09:00 / UTC 00:00 / 미장 22:30 KST 시작점 기준 ORB |
| **출처** | [Netpicks 3-Bar Reversal](https://www.netpicks.com/3-bar-reversal-pattern/), [TradeThatSwing ORB](https://tradethatswing.com/opening-range-breakout-strategy-up-400-this-year/), [BuildAlpha ORB](https://www.buildalpha.com/opening-range-breakout/) |

---

## 2. 봇 추가 가능한 신규 시그널 엔진 후보 (구조화)

| # | 엔진 이름 | 진입 조건 | SL | TP1 | TP2 | 외부 데이터 | 중복 | 우선순위 |
|---|---|---|---|---|---|---|---|---|
| 1 | **WyckoffSpringEngine** | 50봉 swing low 거짓 이탈 + 1~2봉 내 종가 복귀 + 이탈봉 vol≥avg×1.5 + 복귀봉 vol↓ | swing low − ATR(14)×0.3 | 1.5R (TR 중앙) | 3R (TR 상단/돌파) | X | 신규 (LiquidationRecover와 유사하나 OI 청산 X, swing low 트랩 기반) | **P0** |
| 2 | **WyckoffUTADEngine** | 위 미러 (swing high 거짓 돌파) | swing high + ATR(14)×0.3 | 1.5R | 3R | X | 신규 | **P0** |
| 3 | **TDSequential13Engine** | TD Setup 9 perfected + Countdown 13 (low ≤ 8봉 close 조건) | 13봉 low − ATR(14)×0.5 | 1R | 2R (9봉 구간 mid) | X | 신규 (어떤 엔진도 카운팅 기반 X) | **P0** |
| 4 | **TurtleSoupEngine** | 20봉 신저가 + 직전 20봉 저점이 ≥3봉 이전 + 다음봉 직전 저점 재돌파 (long) | 신저가 − ATR×0.3 | 1.5R | 3R | X | 신규 (Fibonacci는 되돌림, 이것은 false breakout) | **P1** |
| 5 | **HolyGrailADXEngine** | ADX(14) > 30 + 가격이 20 EMA 터치(되돌림) + 트리거봉 high 돌파 | 20 EMA − ATR×0.5 | 1R | 2R | X | **TrendPullback과 일부 중복** (TrendPullback은 ADX 필터 없음 → ADX 강제 시 보완 엔진으로 차별화) | P2 |
| 6 | **BollingerWBottomEngine** | 더블 바텀 형성 + 2차 저점 가격 < 1차 저점 but BB 하단보다 위 + 거래량 감소 | 2차 저점 − ATR×0.3 | 1차/2차 사이 mid | BB 중심선 | X | 신규 (VolatilityContraction은 스퀴즈 분출, 이것은 더블 바텀) | **P1** |
| 7 | **BollingerMTopEngine** | 위 미러 | 2차 고점 + ATR×0.3 | 동 | 동 | X | 신규 | P1 |
| 8 | **AlBrooksSecondEntryEngine** | 1차 진입 시그널 실패(SL hit 또는 무진입) + 같은 방향 2차 시그널 발생 (10봉 이내) | 2차 시그널의 swing | 1.5R | 3R | X | **메타 엔진** (다른 엔진 위에 얹는 wrapper). 신규 | **P0** |
| 9 | **FailedBreakoutFailureEngine** | (1) 레인지 돌파 (2) 반전봉으로 실패 (3) 반대 이탈 (4) 원래 방향 회복 → 원래 방향 진입 | step3 극단점 | 1.5R | 3R (직전 레인지 폭) | X | 신규 (Brooks Failed Failure) | **P1** |
| 10 | **DowConfirmationFilterEngine** | BTC + ETH 모두 HH/HL 동기화 시 long 시그널 가중치 +, 한쪽만 HH 시 -. (단독 엔진 X, **필터/가중치 메타엔진**) | n/a | n/a | n/a | X | 메타필터 | P2 |
| 11 | **OpeningRangeBreakoutEngine** | KST 09:00 / UTC 00:00 / 미장 22:30 KST 등 핵심 세션 시작 후 첫 30분 high/low. 그 후 close가 OR 돌파 + 거래량 ≥ 직전 5봉 평균 ×1.5 | OR 반대편 | OR 폭 × 1 | OR 폭 × 2 | X | 신규 (VWAPReclaim과 다름. VWAP은 누적가격, ORB는 세션 초기 범위) | **P1** |
| 12 | **ThreeBarReversalEngine** | 봉1 추세 / 봉2 반대 강한 봉 / 봉3 종가가 봉1·봉2 극단 돌파 (반대 방향) | 봉2 반대극단 | 1R | 2R | X | 신규 (MomentumBurst는 MACD+Stoch, 이것은 순수 캔들 3봉 패턴) | P2 |

> 봇 정책 부합 검증: 모든 후보가 (a) 외부 데이터 의존 X (모두 가격/거래량만) (b) 15m/1h/4h/1d 적용 가능 (c) paper/binance_virtual 호환 (d) `engine/decide/signal/` 하위에 단일 모듈로 구현 가능.

---

## 3. 즉시 구현 권장 Top 3

### 1순위: **WyckoffSpringEngine + WyckoffUTADEngine** (페어)

**선정 사유**
- 코인 선물 시장은 **레버리지 청산 사냥**이 빈번해 swing low 거짓 이탈 패턴이 구조적으로 자주 발생.
- 기존 `LiquidationRecover`는 청산 데이터(외부) 기반인데 Wyckoff Spring은 **순수 가격+거래량**만으로 동일 현상 포착 → 외부 데이터 다운 시에도 동작.
- 진입 조건이 명확한 수치(swing low 이탈 + 1~2봉 복귀 + vol 배수)로 코드화 즉시 가능.
- Long/Short 페어로 추가하면 11개 엔진의 long/short 균형도 보강.
- **예상 효과**: 추세 종료 직전 false breakout 구간 진입 → R 효율 우수 (SL ATR×0.3, TP 1.5~3R).

### 2순위: **AlBrooksSecondEntryEngine** (메타 엔진)

**선정 사유**
- 신규 진입 패턴이 아닌 **기존 11개 엔진 위에 얹는 wrapper**. 각 엔진의 첫 시그널이 실패한 직후 동일 방향 2차 시그널 발생 시 진입 → 통계적으로 2차 진입 승률이 1차보다 높음(Al Brooks).
- 구현 부담 적음 (`engine/decide/signal/_base.py`에 last_signal_failed 플래그 + 10봉 윈도우 추적 로직 추가).
- 모든 엔진의 승률을 평균적으로 끌어올리는 효과 → ROI 대비 코드량 최소.
- Mark Douglas의 "메커닉 시스템 + 표본의 확률" 철학과 부합 (단일 진입 의존 X, 2회 룰).

### 3순위: **TDSequential13Engine**

**선정 사유**
- 우리 11개 엔진 중 **카운팅 기반(시간 누적) 엔진이 전혀 없음** → 진입 다양성 확보.
- 1h / 4h 타임프레임에서 신뢰성 높음(코인 8h, 1d도 검증된 시장).
- 진입 룰이 결정론적(if/then) → Mark Douglas의 "mechanical" 정의에 완벽 부합.
- TP/SL이 명확한 Risk Level 정의 있음 → 백테스트·운영 표준화 쉬움.
- 카운트다운이 미완성이면 아예 신호 X → false positive 적음.

---

## 4. 참고 URL

1. [Wyckoff Method - Wyckoff Analytics](https://www.wyckoffanalytics.com/wyckoff-method/)
2. [The Wyckoff Method Tutorial - StockCharts](https://chartschool.stockcharts.com/table-of-contents/market-analysis/wyckoff-analysis-articles/the-wyckoff-method-a-tutorial)
3. [Decoding Wyckoff Schematics - PriceActionNinja](https://priceactionninja.com/decoding-wyckoff-schematics-the-ultimate-cheat-sheet/)
4. [DeMARK 9-13](https://demark.com/9-13/)
5. [DeMARK Sequential Indicator](https://demark.com/sequential-indicator/)
6. [TD Sequential - LiteFinance](https://www.litefinance.org/blog/for-professionals/technical-analysis-tool-by-tom-demark-td-sequential/)
7. [Linda Raschke Holy Grail - TradersMastermind](https://tradersmastermind.com/linda-raschke-trading-strategy/)
8. [Turtle Soup Pattern - OxfordStrat](https://oxfordstrat.com/trading-strategies/turtle-soup-plus-1/)
9. [Linda Raschke 5 Patterns - Trading Literacy](https://tradingliteracy.com/linda-raschke-5-trading-patterns/)
10. [Brooks Trading Course](https://www.brookstradingcourse.com/trade-price-action/)
11. [Al Brooks Failed Failure - Brooks Forum](https://www.brookstradingcourse.com/support-forum/general-trading-discussion/failed-failur/)
12. [10 Al Brooks Price Action Lessons - Trasignal](https://trasignal.com/blog/forex/price-action-trends-by-al-brooks/)
13. [Bollinger Band 22 Rules](https://www.bollingerbands.com/bollinger-band-rules)
14. [%b Indicator - StockCharts](https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-indicators/b-indicator)
15. [Williams %R Lesson 3](http://williamspercentr.com/lesson3)
16. [Larry Williams Strategies - QuantifiedStrategies](https://www.quantifiedstrategies.com/larry-williams-trading-strategies/)
17. [Mark Douglas Trading Psychology - MindMathMoney](https://www.mindmathmoney.com/articles/the-psychology-of-trading-why-traders-lose-money-mark-douglass-insights)
18. [Edge Like a Casino - Flicker Trading](https://flickertrading.com/trading-an-edge-like-a-casino/)
19. [Dow Theory - Zerodha Varsity](https://zerodha.com/varsity/chapter/dow-theory-part-1/)
20. [Dow Theory - StockCharts](https://chartschool.stockcharts.com/table-of-contents/market-analysis/dow-theory)
21. [3-Bar Reversal - Netpicks](https://www.netpicks.com/3-bar-reversal-pattern/)
22. [Opening Range Breakout - TradeThatSwing](https://tradethatswing.com/opening-range-breakout-strategy-up-400-this-year/)
23. [ORB Strategy - BuildAlpha](https://www.buildalpha.com/opening-range-breakout/)

---

## 5. 다음 단계 권고

1. **WyckoffSpringEngine / WyckoffUTADEngine** 우선 구현 → `engine/decide/signal/wyckoff_spring.py`, `engine/decide/signal/wyckoff_utad.py`.
2. **AlBrooksSecondEntryEngine** 은 `engine/decide/signal/_meta_second_entry.py` 로 별도 모듈, 기존 엔진의 시그널을 감시하는 래퍼 구조.
3. **TDSequential13Engine** 은 `engine/decide/signal/td_sequential.py` — Buy/Sell Countdown 별도 함수.
4. 각 엔진은 paper 모드 1주 격리 운영 → 표본 ≥ 30 확보 후 binance_virtual 승급 (Mark Douglas의 mechanical edge 원칙 적용).
