# CRYPTO PROJECT 고승률·단기 수익 극대화 전략 레포트

작성일: 2026-05-16  
대상: CRYPTO_PROJECT Binance Futures virtual/testnet 자동매매 시스템  
목표: 손실은 짧게 제한하고, 유리한 시간대와 유리한 방향에서만 진입해 단기 수익 기회를 극대화한다.

> 전제: 이 문서는 실거래 활성화 지시가 아니다. 현재 프로젝트 방향은 Binance virtual/testnet 검증이며, Binance mainnet/live 주문은 계속 차단해야 한다.

---

## 0. 결론 요약

현재 시스템은 이미 단순 지표 봇을 넘어서 있다.

- `market_bias`가 미국 지수, 이벤트, 소셜, 유동성, 변동성을 component 방식으로 합산한다.
- `confluence.py`가 `block_long` / `block_short`를 분리해 롱과 숏을 독립적으로 차단할 수 있다.
- 신호 엔진은 `TrendPullback`, `Breakdown`, `VolatilityContraction`, `LiquidationRecover`, `FundingFlow`로 분리되어 있다.
- `RiskEngine`은 레버리지, 손절 필수, 일일 손실, 연속 손실, 방향 상관 리스크를 강제한다.
- Binance virtual/testnet 주문 어댑터가 있으며 mainnet URL은 차단된다.

하지만 “승률이 높게 나오는 시스템”으로 가려면 다음 5개가 우선이다.

1. `analysis_score` 최고점 하나로 신호를 고르는 구조를 버리고, regime별 `StrategyRouter`를 둔다.
2. 각 엔진마다 `entry_quality_score`, `expected_R`, `regime_fit`을 따로 계산한다.
3. Binance public data를 더 끌어와 펀딩/OI/롱숏/테이커 체결/청산을 방향성 필터로 쓴다.
4. 엔진별 성과 통계가 쌓이기 전에는 파라미터를 공격적으로 키우지 않는다.
5. SL/TP 실행과 reduce-only/partial-fill 상태 안정화가 끝나기 전에는 “고수익 운용”을 열면 안 된다.

핵심 방향은 “더 자주 매매”가 아니라 “A+ 구간만 매매”다. 단기 수익을 노리려면 진입 횟수를 늘리는 쪽보다, 진입 조건을 더 날카롭게 하고 이기는 구간에서만 size를 올리는 쪽이 맞다.

---

## 1. 현재 시스템 분석

### 1.1 전체 흐름

현재 실행 흐름은 다음과 같다.

1. `main.py`
   - `Settings`를 `BINANCE_VIRTUAL_MODE`로 로드한다.
   - `--once` 실행 시 scanner가 snapshot을 만든다.
   - 5개 signal engine을 모두 평가한다.
   - 후보 중 `analysis_score`가 가장 높은 신호 하나를 선택한다.
   - 실행이 켜져 있으면 `Executor -> RiskEngine -> BinanceFuturesVirtualBroker`로 주문한다.

2. `engine/observe/scanner/market_data.py`
   - `MarketSnapshot` 표준 schema를 제공한다.
   - live mode에서는 Binance public data, 미국 지수, 이벤트, 실적, 소셜 이벤트를 결합한다.

3. `engine/observe/analysis/confluence.py`
   - MTF, volatility, event risk, market bias, orderbook을 합산한다.
   - 현재는 `block_long`, `block_short`가 분리되어 롱/숏 엔진이 각자 자기 방향 차단 여부를 본다.

4. `engine/decide/signal/*`
   - `TrendPullback`: 상승 추세 눌림 롱.
   - `Breakdown`: 하락 추세 데드캣 이탈 숏.
   - `VolatilityContraction`: BB squeeze 이후 방향성 확장.
   - `LiquidationRecover`: stop hunt + liquidation sweep 이후 되돌림.
   - `FundingFlow`: 중립 펀딩 + OI 확장 + 추세 정렬.

5. `engine/risk/risk/risk_engine.py`
   - 손절 필수, 레버리지 cap, 일일 손실, 연속 손실, 같은 방향 포지션 제한을 확인한다.

6. `engine/execute/execution/binance_virtual.py`
   - Binance USD-M Futures demo/testnet URL만 허용한다.
   - 주문 전 isolated margin / leverage 설정을 시도한다.

### 1.2 강점

- 전략 엔진이 분리되어 있어 구조 붕괴 가능성이 낮다.
- 미국 주식시장, 이벤트, 펀딩, OI, orderbook, MTF를 결합하려는 방향이 좋다.
- `block_long` / `block_short` 분리는 매우 중요하다. 이 구조 덕분에 “롱은 금지하지만 숏은 허용” 같은 판단이 가능하다.
- `max_same_direction_positions=1`은 코인 간 상관 리스크를 줄이는 데 효과적이다.
- `LiquidationRecover`가 우선순위 맨 앞에 있는 것은 시간 민감 이벤트 처리 관점에서 타당하다.

### 1.3 가장 큰 약점

#### A. 신호 선택 기준이 아직 EV 기준이 아니다

현재 `main.py`는 다음 방식으로 후보를 선택한다.

```python
signal = max(candidates, key=lambda s: s.analysis_score)
```

문제는 `analysis_score`가 “시장 상태 점수”에 가깝고, 각 전략의 실제 승률·손익비·슬리피지·시간대 적합성을 반영하지 않는다는 점이다.

예를 들어:

- `LiquidationRecover`: 이벤트 기반, 빠른 반전형.
- `TrendPullback`: 추세 추종형.
- `VolatilityContraction`: 변동성 확장형.
- `FundingFlow`: 포지션 빌드업 추종형.

이 네 전략은 서로 다른 장에서 강하다. 한 점수로 비교하면 “좋은 장에 맞는 전략”이 아니라 “보너스가 붙은 전략”이 뽑힐 수 있다.

#### B. 실행 후 SL/TP 생명주기가 아직 핵심 루프에 묶여 있지 않다

`Executor`는 entry market order를 제출하지만, `BinanceFuturesVirtualBroker`의 `new_order()`에는 stop-loss/take-profit 조건 주문이 같이 전송되지 않는다. SL/TP는 `Position` 객체에는 저장되지만, `main.py --once` 흐름에서는 `PositionMonitor`가 지속 실행되지 않는다.

단기 고수익 시스템에서 이것은 P0 리스크다. 손실 최소화의 본질은 “분석을 잘하는 것”보다 “틀렸을 때 자동으로 잘리는 것”이다.

#### C. Binance exchange filter가 아직 전략 전면에 없다

Binance 공식 `exchangeInfo`는 `PRICE_FILTER`, `LOT_SIZE`, `MARKET_LOT_SIZE`, `MIN_NOTIONAL` 같은 symbol별 제약을 제공한다. 현재 수량은 8자리 floor 처리만 하고 있어 실전형 테스트에서 reject가 날 수 있다.

#### D. partial fill / reduce-only local accounting 보완 필요

현재 partial fill은 `PARTIALLY_FILLED`로 기록하고 local position에는 반영하지 않는다. 실제 거래소 상태와 로컬 상태가 갈라질 수 있다.

또한 reduce-only 주문은 거래소가 막아줄 가능성이 높지만, 로컬 회계에서도 명확히 막아야 한다. 특히 `SELL reduce_only=True`인데 로컬 포지션이 없거나 숏 포지션인 경우, 로컬 상태가 잘못 갱신되지 않도록 방어해야 한다.

#### E. 성과 귀속이 부족하다

`TradeLogger`와 journal은 존재하지만, 현재 목표에 필요한 것은 “엔진별/장세별/점수구간별 성과”다.

필수로 봐야 할 통계:

- engine별 win rate
- engine별 profit factor
- engine별 expectancy R
- market_bias posture별 성과
- event window별 성과
- score bucket별 성과: 60-69, 70-79, 80-89, 90+
- MFE/MAE: 진입 후 얼마까지 유리/불리하게 갔는지
- SL/TP 도달 전 평균 체류 시간

---

## 2. 조사 기반 전략 원칙

### 2.1 추세추종은 근거가 있지만, 단기에서는 필터가 승률을 결정한다

Moskowitz, Ooi, Pedersen의 time-series momentum 연구는 여러 futures/forward 시장에서 자기 자신의 과거 수익률이 이후 수익률을 예측하는 경향을 보였다고 정리한다. Hurst, Ooi, Pedersen의 trend-following 장기 연구도 1880년 이후 여러 시장에서 추세추종이 장기적으로 의미 있는 결과를 냈다고 보고한다.

시스템 적용:

- `TrendPullback`과 `Breakdown`은 유지한다.
- 다만 모든 추세에서 진입하지 말고, 미국 risk-on/risk-off 바이어스와 4h/1h/15m 정렬이 맞을 때만 진입한다.
- 추세추종형 전략은 “초반 돌파 추격”보다 “추세 방향 눌림/되돌림 후 재돌파”가 승률 관점에서 유리하다.

### 2.2 코인은 이제 미국 지수와 분리해서 보면 안 된다

IMF는 코로나 이후 crypto와 주식의 상관이 커졌고, Bitcoin이 위험자산처럼 행동하는 시간이 많아졌다고 분석한다. 2025년 arXiv 연구도 Bitcoin이 Nasdaq 100, S&P 500과 더 통합된 금융자산으로 변하고 있다고 정리한다.

시스템 적용:

- Nasdaq/S&P/VIX/DXY/미국채 금리는 “참고 지표”가 아니라 방향성 필터로 둔다.
- 미국 장 시작 전후, FOMC/CPI/NFP 같은 macro event window는 따로 regime을 둔다.
- crypto 자체가 강해도 미국 위험자산 환경이 급격히 risk-off면 롱 size를 줄이거나 stand-down한다.

### 2.3 CPI/FOMC는 변동성 기회이지만, 첫 캔들은 도박에 가깝다

고빈도 연구는 FOMC와 CPI 발표가 Bitcoin의 realized volatility와 volume에 큰 영향을 준다고 보고한다. 특히 FOMC 발표일에는 초기 반응이 이후 몇 시간 안에 되돌려지는 현상도 관찰됐다.

시스템 적용:

- 발표 직전 신규 진입 금지: 최소 30분 전.
- 발표 직후 첫 5-15분 추격 금지.
- post-event는 두 가지 모드만 허용한다.
  - 방향 지속형: 발표 후 15m 종가 2개가 같은 방향이고 OI/volume이 동행.
  - 페이드형: 첫 급등/급락 이후 liquidation sweep + 실패 돌파 확인.

### 2.4 기술적 분석은 단독보다 구조화된 조합일 때 가치가 크다

Hudson and Urquhart는 여러 crypto 시장에서 technical trading rule이 예측력과 수익성을 보였지만, Bitcoin out-of-sample predictability는 약해졌다고 경고한다. crypto trading survey도 기술적 분석, ML, risk management, market condition 연구를 같이 다룬다.

시스템 적용:

- RSI/EMA/BB 단독 신호는 금지한다.
- 최소 조합:
  - macro/event regime
  - 4h/1h 방향
  - 15m entry pattern
  - volume 또는 taker flow
  - funding/OI crowding 필터
  - spread/slippage 필터

### 2.5 Binance public data는 이 시스템의 edge 재료다

Binance USD-M Futures 공식 문서 기준으로 다음 데이터는 모두 전략 입력으로 사용할 수 있다.

- `premiumIndex`: mark price, index price, latest funding rate.
- `fundingRate`: funding history.
- `openInterestHist`: OI 통계.
- `globalLongShortAccountRatio`: 전체 계정 long/short ratio.
- `takerlongshortRatio`: taker buy/sell volume.
- `basis`: futures price와 index price의 basis.
- `depth`: orderbook.
- `forceOrder` websocket: liquidation order snapshot stream.
- `exchangeInfo`: tick size, step size, min notional 등 거래소 필터.

시스템 적용:

- 현재 `MarketSnapshot`에 있는 `funding_rate`, `open_interest_change_pct`, `long_short_ratio`, `liquidation_usdt`, `basis_pct`, `orderbook`를 실제 Binance 데이터로 더 촘촘히 채운다.
- orderbook은 스푸핑 가능성이 크므로 standalone 방향성 신호가 아니라 entry timing 보조로만 둔다.
- liquidation은 절대값 200k 고정이 아니라 symbol별 percentile 기반으로 바꾼다.

---

## 3. 고승률 전략 설계

### 3.1 시스템의 철학

단기 고수익 목표는 “많이 맞히기”가 아니라 “틀릴 만한 자리를 거의 안 들어가기”다.

따라서 목표 지표는 다음 순서로 둔다.

1. 생존성: mainnet 차단, SL/TP 자동 집행, reduce-only 안정화.
2. 선택성: A+ setup 외에는 진입하지 않음.
3. 기대값: win rate보다 expectancy R 우선.
4. 수익 극대화: 검증된 A+ 구간에서만 size 증가, 불리한 구간에서는 자동 축소.

공식:

```text
Expectancy_R = WinRate * AvgWin_R - (1 - WinRate) * AvgLoss_R
Breakeven_WinRate = AvgLoss_R / (AvgWin_R + AvgLoss_R)
```

예:

- 평균 승리 1R, 평균 손실 1R이면 수수료 전 50% 이상 필요.
- 평균 승리 1.5R, 평균 손실 1R이면 수수료 전 약 40% 이상이면 된다.
- 승률 70%라도 평균 승리 0.3R, 평균 손실 1R이면 장기적으로 위험하다.

즉 “승률 높은 시스템”은 반드시 손익비와 같이 설계해야 한다.

### 3.2 A+ setup 기준

아래 7개 조건 중 6개 이상 만족할 때만 normal size, 7개 모두 만족하면 aggressive testnet size 후보로 본다.

1. Macro/Bias 정렬
   - long: `market_bias.posture == long_favored` 또는 daily bias long confidence >= 70.
   - short: `market_bias.posture == short_favored` 또는 daily bias short confidence >= 70.
   - two_way면 size 0.5배 또는 liquidation setup만 허용.

2. Event risk 안정
   - `event_risk.gate == NORMAL`.
   - high-impact macro 발표 30분 전부터 신규 진입 금지.
   - 발표 후 첫 5-15분은 추격 금지.

3. MTF 정렬
   - long: 4h가 명확한 bear가 아니고, 1h EMA20 > EMA50.
   - short: 4h가 명확한 bull이 아니고, 1h EMA20 < EMA50.

4. Entry pattern 품질
   - long: 15m pullback 후 EMA20 reclaim 또는 key level reclaim.
   - short: 15m dead-cat rejection 후 previous low breakdown.
   - squeeze: BB width contraction + range break + volume 확장.

5. Flow 확인
   - OI가 가격 방향과 동행한다.
   - taker buy/sell ratio가 방향과 맞는다.
   - funding이 과열되지 않았다.

6. Liquidity/Execution 조건
   - spread가 낮다.
   - 24h quote volume이 충분하다.
   - Binance exchange filter 기준으로 수량/가격 reject 가능성이 없다.

7. Risk/Reward 조건
   - scalp: TP1까지 최소 0.6R 이상, TP2까지 1.5R 이상.
   - swing: TP1 1.5R, TP2 3R 이상.
   - 손절 위치가 구조적으로 의미 있는 level 밖에 있다.

---

## 4. 전략 플레이북

### 4.1 Playbook A: Risk-On Trend Pullback Long

목적:
- 미국 risk-on 환경에서 BTC/ETH/SOL/XRP의 추세 눌림을 먹는다.

사용 엔진:
- `TrendPullbackSignalEngine`
- 보조: `FundingFlowSignalEngine` long

필수 조건:

- Nasdaq 또는 S&P500 상승, VIX 하락 또는 안정.
- DXY와 10Y yield가 급등하지 않음.
- 4h 상승 또는 최소 중립, 1h EMA20 > EMA50.
- 15m에서 EMA20 근처 눌림 후 previous high 돌파.
- funding rate가 높지 않음.
- OI가 증가하면서 가격이 상승.
- taker buy/sell ratio > 1.10.

진입 금지:

- CPI/FOMC/NFP 30분 전.
- funding이 이미 과열.
- RSI가 과열인데 volume이 감소.
- BTC는 약하고 알트만 튀는 경우.

운용:

- TP1 40-50% 부분청산 후 SL을 BE로 이동.
- TP2는 ATR trail 또는 1h EMA20 이탈까지 홀딩.
- A+에서만 2차 pyramid 허용. 물타기는 금지, 불타기만 허용.

### 4.2 Playbook B: Risk-Off Breakdown Short

목적:
- 미국 risk-off 또는 crypto 자체 약세장에서 데드캣 반등 실패를 숏으로 먹는다.

사용 엔진:
- `BreakdownSignalEngine`
- 보조: `VolatilityContractionSignalEngine` short

필수 조건:

- Nasdaq/S&P 약세, VIX 상승, DXY 또는 10Y yield 상승.
- 4h 상승추세가 아니고 1h EMA20 < EMA50.
- 15m에서 EMA20 근처 반등 실패 후 previous low 이탈.
- funding이 과도하게 음수로 치우치지 않음. 이미 숏이 crowded면 추격 금지.
- OI 증가 + 가격 하락이면 trend short 우선.
- OI 감소 + 가격 하락이면 liquidation flush일 가능성이 커서 추격 숏 size 축소.

운용:

- TP1 후 BE 이동은 필수.
- 급락 후 RSI < 22면 신규 숏 금지.
- 청산 cluster가 나온 직후에는 Breakdown보다 LiquidationRecover short/long 판단을 우선한다.

### 4.3 Playbook C: Liquidation Sweep Reversal

목적:
- 코인 선물의 강점인 청산/스탑헌팅 구조를 이용한다.

사용 엔진:
- `LiquidationRecoverSignalEngine`

현재 보완:
- `_LIQ_THRESHOLD_USDT = 200_000` 고정값은 symbol별 유동성 차이를 반영하지 못한다.
- `BTCUSDT`와 `XRPUSDT`의 의미 있는 청산 규모는 다르므로 percentile 방식이 필요하다.

권장 조건:

- 최근 30일 symbol별 liquidation notional의 80-90 percentile 이상.
- sweep candle이 직전 range high/low 또는 key level을 뚫음.
- 다음 15m candle이 sweep candle의 반대편을 회수.
- volume >= 평균의 1.2배.
- OI 감소 + 가격 회복이면 forced liquidation 종료 가능성.
- funding/long-short ratio가 한 방향으로 crowded였을수록 신뢰도 상승.

운용:

- 이 전략은 빈도는 낮지만 승률 후보가 높다.
- 단, macro event 첫 캔들에는 사용하지 않는다. 첫 반응 후 2번째 candle부터 판단한다.

### 4.4 Playbook D: Volatility Squeeze Expansion

목적:
- 조용한 구간 이후 큰 변동성 확장을 먹는다.

사용 엔진:
- `VolatilityContractionSignalEngine`

필수 조건:

- BB squeeze가 명확하다.
- breakout candle volume >= 평균 1.5배로 상향 권장.
- OI가 증가한다.
- taker flow가 방향과 맞는다.
- 1h trend와 같은 방향만 허용한다.

금지 조건:

- 발표 30분 전.
- orderbook만 방향을 가리키고 candle/volume/OI가 동행하지 않는 경우.
- spread 확대 또는 stale data.

### 4.5 Playbook E: Funding + OI Flow

목적:
- 펀딩 중립 상태에서 새 포지션이 쌓이며 방향이 생기는 구간을 따라간다.

사용 엔진:
- `FundingFlowSignalEngine`

현재 조건:
- `abs(funding_rate) < 0.0001`
- `open_interest_change_pct > 3.0`
- 1h trend 정렬
- 15m EMA20 돌파/이탈

보완:

- OI 증가가 가격 방향과 같은지 확인해야 한다.
- taker buy/sell volume을 추가해야 한다.
- OI 증가 + 가격 횡보는 trap 가능성이 있어 wait.
- OI 증가 + 가격 상승 + taker buy 우세는 long.
- OI 증가 + 가격 하락 + taker sell 우세는 short.

---

## 5. StrategyRouter 설계 권장

### 5.1 현재 방식

```text
모든 엔진 평가
-> candidate 생성
-> analysis_score 최고 신호 선택
```

### 5.2 권장 방식

```text
MarketSnapshot
-> AnalysisReport
-> RegimeClassifier
-> StrategyRouter
-> Engine별 Candidate 평가
-> QualityScore + ExpectedR + RegimeFit 계산
-> RiskProfile 결정
-> RiskEngine
-> Execution
```

### 5.3 신규 dataclass 제안

```python
@dataclass(frozen=True)
class StrategyCandidate:
    engine_id: str
    symbol: str
    side: str
    entry_price: float
    stop_loss: float
    take_profit_1: float
    take_profit_2: float
    quality_score: int
    expected_r: float
    regime: str
    risk_profile: str
    reasons: tuple[str, ...]
```

### 5.4 Router 정책

| Regime | 허용 엔진 | 차단/축소 |
|---|---|---|
| `long_favored` | TrendPullback long, FundingFlow long, Squeeze long | 일반 short 차단 |
| `short_favored` | Breakdown short, FundingFlow short, Squeeze short | 일반 long 차단 |
| `two_way` | LiquidationRecover, Squeeze A+만 | Trend 추격 size 0.5배 |
| `stand_down` | 없음 | 전면 차단 |
| `macro_pre_event` | 없음 | 발표 전 신규 진입 차단 |
| `macro_post_event` | direction-confirmed 또는 sweep-fade만 | 첫 캔들 추격 금지 |

### 5.5 점수 기준

| Score | 의미 | 행동 |
|---:|---|---|
| 90-100 | A++ | testnet에서만 공격 size 후보 |
| 80-89 | A+ | normal entry |
| 70-79 | B | scan/alert only 또는 half size |
| 60-69 | C | 기록만 |
| <60 | Reject | 진입 없음 |

---

## 6. 데이터 확장 우선순위

### 6.1 `MarketSnapshot` 확장 권장 필드

```python
spread_bps: Optional[float]
quote_volume_24h: Optional[float]
taker_buy_sell_ratio_5m: Optional[float]
taker_buy_sell_ratio_15m: Optional[float]
top_trader_long_short_ratio: Optional[float]
open_interest_change_5m_pct: Optional[float]
open_interest_change_15m_pct: Optional[float]
open_interest_change_1h_pct: Optional[float]
liquidation_buy_usdt_5m: Optional[float]
liquidation_sell_usdt_5m: Optional[float]
funding_zscore_30d: Optional[float]
data_freshness_ms: Optional[int]
is_stale: bool
```

### 6.2 Binance endpoint 연결

| 데이터 | Binance endpoint | 전략 사용 |
|---|---|---|
| mark/index/funding | `GET /fapi/v1/premiumIndex` | basis, funding, mark 기준 SL |
| funding history | `GET /fapi/v1/fundingRate` | funding z-score |
| OI history | `GET /futures/data/openInterestHist` | OI expansion |
| long/short ratio | `GET /futures/data/globalLongShortAccountRatio` | crowding |
| taker flow | `GET /futures/data/takerlongshortRatio` | breakout confirmation |
| basis | `GET /futures/data/basis` | futures premium/dislocation |
| orderbook | `GET /fapi/v1/depth` | spread, imbalance, timing |
| liquidation | `<symbol>@forceOrder` websocket | sweep/reversal |
| exchange filters | `GET /fapi/v1/exchangeInfo` | tick/step/min notional |

### 6.3 orderbook weight 제한

Orderbook은 조작 가능성이 크다. 따라서:

- 방향성 bias 단독 생성 금지.
- entry timing 보조만 허용.
- total quality score 기여도는 최대 10-15%로 제한.
- spread가 넓어지는 경우에는 오히려 진입 차단 신호로 우선 사용한다.

---

## 7. 리스크 운용: 손실 최소화 + 수익 극대화

### 7.1 기본 risk profile

현재 기본값:

- `max_risk_per_trade_pct = 0.005` 즉 0.5%
- `max_daily_loss_pct = 0.03` 즉 3%
- `max_consecutive_losses = 3`
- `max_leverage = 2`
- `max_same_direction_positions = 1`

이 기본값은 좋다. 단기 고수익을 위해 무작정 레버리지를 올리는 것보다, score별 risk budget을 다르게 두는 것이 낫다.

권장:

| Setup | Risk per trade | 조건 |
|---|---:|---|
| B | 0% 또는 scan only | score 70-79 |
| A | 0.3-0.5% | score 80-89 |
| A+ | 0.5-0.75% | score 90+, 30개 이상 표본에서 PF>1.5 |
| A++ | 0.75-1.0% | testnet 100개 이상 표본, MDD 안정 |

### 7.2 손실 제한

필수:

- 2연속 손실 시 30분 cooldown.
- 3연속 손실 시 당일 신규 진입 중단.
- daily -2R 도달 시 신규 진입 중단.
- macro event 직후 SL 2회 발생 시 4시간 stand-down.
- 같은 방향 포지션은 현재처럼 1개만 유지.

### 7.3 수익 극대화

허용:

- TP1 후 SL -> BE.
- 추세가 살아 있을 때 runner 유지.
- pyramid는 오직 수익 중인 포지션에만 허용.
- pyramid 후 전체 포지션의 평균 손절 위험이 최초 risk budget을 넘으면 금지.

금지:

- 물타기.
- SL 넓히기.
- 손절 직후 같은 방향 즉시 재진입.
- macro 첫 캔들 추격.

---

## 8. 실행 안정성 P0

전략 승률보다 먼저 해결해야 할 실행 안정성이다.

### 8.1 SL/TP 자동 집행 구조

현재 `PositionMonitor`는 있지만 `main.py --once`의 핵심 루프에 붙어 있지 않다. Binance virtual 주문 후 프로세스가 끝나면 SL/TP 감시가 이어지지 않는다.

권장:

1. `--run` 또는 daemon loop 추가.
2. 열린 포지션이 있으면 `PositionMonitor.check_and_act()`를 interval마다 실행.
3. 가능하면 Binance conditional order를 별도 구현해 exchange-side SL을 둔다.
4. Telegram에 SL/TP/BE 이동/partial close 알림을 보낸다.

### 8.2 Binance filter layer

추가 파일 후보:

- `engine/execute/execution/binance_filters.py`

역할:

- `exchangeInfo`에서 symbol별 `tickSize`, `stepSize`, `minQty`, `minNotional` 로드.
- 수량/가격을 거래소 규칙에 맞게 round.
- reject가 예상되면 주문 전 차단.

### 8.3 partial fill 처리

현재 partial fill은 local position에 반영하지 않는다. 개선:

- partial fill 수량만큼 local position 반영.
- remaining quantity는 cancel 또는 timeout 후 reconcile.
- journal에 `filled_qty`, `remaining_qty`, `avg_price` 기록.

### 8.4 reduce-only 회계 방어

개선:

- reduce-only SELL은 반드시 LONG position이 있을 때만 local close.
- reduce-only BUY는 반드시 SHORT position이 있을 때만 local close.
- position side가 다르면 local update 금지.
- risk gate에서도 reduce-only close quantity와 side를 검증.

---

## 9. 성과 검증 체계

### 9.1 최소 통계 단위

전략 튜닝 전에 아래 단위로 성과를 분리한다.

- engine_id
- symbol
- side
- market_bias posture
- event regime
- volatility zone
- trade_style: scalp/swing
- quality score bucket
- time window: Asia / London / US premarket / US regular / US close

### 9.2 핵심 지표

| 지표 | 목표 |
|---|---|
| Win rate | A+ setup 기준 58-65% 이상 후보 |
| Profit factor | 1.5 이상 |
| Expectancy R | +0.25R 이상 |
| Avg loss R | -1R 이하 유지 |
| Max daily drawdown | -2R~-3R 제한 |
| MFE/MAE | TP/SL 조정 근거 |
| Median holding time | scalp/swing 분류 검증 |
| Slippage bps | symbol별 size 제한 |
| Reject rate | exchange filter 품질 |

### 9.3 자동 disable 규칙

엔진별 최근 30 closed trades 기준:

- PF < 1.0이면 해당 엔진 scan-only.
- expectancy_R < 0이면 size 0.
- win rate < 45%이고 avg win <= avg loss면 disable.
- macro event window에서 3연속 SL이면 해당 window 차단.

---

## 10. 구현 로드맵

### STEP 1: 실행 안전성 고정

우선순위: P0

작업:

- `PositionMonitor`를 실제 loop에 연결.
- reduce-only side 검증.
- partial fill 처리.
- Binance exchange filter layer 추가.

이유:

- 손실 최소화의 기반이다.
- 이 단계 전에는 공격적 size를 키우면 안 된다.

### STEP 2: StrategyRouter 추가

우선순위: P0/P1

파일 후보:

- `engine/decide/signal/router.py`
- `engine/decide/signal/entry_quality.py`
- `engine/decide/signal/types.py`

작업:

- 모든 엔진 후보를 `StrategyCandidate`로 표준화.
- regime별 허용 엔진 결정.
- `analysis_score` 대신 `quality_score`, `expected_R`, `regime_fit`로 선택.

### STEP 3: Binance data 확장

우선순위: P1

파일:

- `engine/observe/scanner/binance_live_client.py`
- `engine/observe/scanner/market_data.py`

작업:

- taker buy/sell ratio 추가.
- top trader ratio 추가.
- funding z-score 추가.
- spread bps 계산.
- liquidation websocket 수집기 추가.
- OI 5m/15m/1h 변화율 동시 제공.

### STEP 4: 성과 귀속/리뷰 강화

우선순위: P1

파일 후보:

- `engine/learn/review/performance_attribution.py`
- `engine/learn/review/strategy_metrics.py`

작업:

- engine별 closed trade 통계.
- score bucket별 성과.
- regime별 성과.
- Telegram daily review.

### STEP 5: 공격 운용 프로파일

우선순위: P2

조건:

- A+ setup 100개 이상 testnet 표본.
- PF > 1.5.
- expectancy_R > 0.25.
- SL/TP 자동 집행 검증.
- partial fill/reconcile 검증.

작업:

- score 90+에서 risk 0.75% 테스트.
- score 95+에서만 pyramid 허용.
- drawdown이 커지면 자동으로 base risk 복귀.

---

## 11. 즉시 적용 가능한 운영 규칙

오늘부터 바로 적용할 기준:

1. `--once --live-data` 실행은 가능하지만, 실행 전 `--no-execute`로 신호 품질을 먼저 본다.
2. macro high-impact 30분 전부터 신규 진입 금지.
3. 하루 첫 2번의 A+ setup만 normal size.
4. 첫 거래가 SL이면 다음 거래는 half size 또는 30분 cooldown.
5. 같은 방향 2개 포지션 금지 유지.
6. funding이 한쪽으로 과열된 경우 trend 추격 금지.
7. orderbook은 entry timing 보조만 사용.
8. liquidation sweep은 symbol별 percentile threshold가 생길 때까지 보수적으로 사용.

---

## 12. 외부 근거 및 참고 링크

- Binance USD-M Futures `exchangeInfo`: https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Exchange-Information
- Binance Mark Price/Funding endpoint: https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Mark-Price
- Binance Funding Rate History: https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Get-Funding-Rate-History
- Binance Open Interest Statistics: https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Open-Interest-Statistics
- Binance Long/Short Ratio: https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Long-Short-Ratio
- Binance Taker Buy/Sell Volume: https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Taker-BuySell-Volume
- Binance Order Book: https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Order-Book
- Binance Liquidation Order Streams: https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams/Liquidation-Order-Streams
- Binance New Order API: https://developers.binance.com/docs/derivatives/usds-margined-futures/trade/rest-api/New-Order
- Moskowitz, Ooi, Pedersen, Time Series Momentum: https://pages.stern.nyu.edu/~lpederse/papers/TimeSeriesMomentum.pdf
- Hurst, Ooi, Pedersen, A Century of Evidence on Trend-Following Investing: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2993026
- Hudson, Urquhart, Technical Analysis and Cryptocurrencies: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=3387950
- Fang et al., Cryptocurrency trading: a comprehensive survey: https://link.springer.com/article/10.1186/s40854-021-00321-6
- IMF, Crypto Prices Move More in Sync With Stocks: https://www.imf.org/en/Blogs/Articles/2022/01/11/crypto-prices-move-more-in-sync-with-stocks-posing-new-risks
- IMF Working Paper, New Evidence on Spillovers Between Crypto Assets and Financial Markets: https://ideas.repec.org/p/imf/imfwpa/2023-213.html
- Bitcoin/Nasdaq/S&P correlation dynamics: https://arxiv.org/abs/2501.09911
- Bitcoin macro announcement volatility: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=4478184
- Expectations of Macroeconomic News Announcements: Bitcoin vs. Traditional Assets: https://ideas.repec.org/a/gam/jrisks/v10y2022i6p123-d837021.html
