# CRYPTO PROJECT System Architecture

> ⚠️ **SUPERSEDED (2026-06-29)** — 본 문서는 옛 구조(engine/scanner·signal·risk 경로, scenario/thesis/grade/
> score-ensemble 미반영)로 **stale**하다. 현행 운영맵 SSOT = **`flow/SYSTEM_FLOW_MAP.md`**(실 런타임 file:line
> 검증 + 단계별 사고과정 + 미흡/갭). 본 문서는 과거 참조용 보존(현행 사실로 인용 금지).

이 문서는 CRYPTO PROJECT의 장기 동반 문서다. 외부 AI, 다른 에이전트, 또는 미래의 작업자가 프로젝트를 이어받을 때 먼저 읽는 시스템 지도 역할을 한다. 코드가 바뀌면 이 파일도 같이 갱신한다.

## 0. 시스템 목표

CRYPTO PROJECT는 코인 선물 자동매매 시스템이다. 단순히 EMA, RSI 같은 차트 지표만 보고 진입하는 봇이 아니다. 목표는 다음 네 가지 판단 축을 합쳐 특정 시점의 롱/숏 우위를 정하고, 리스크 게이트를 통과한 주문만 Binance Futures 가상매매/testnet으로 보내는 것이다.

1. 미국 리스크 자산 환경
   - Nasdaq, S&P 500, VIX, 달러, 미국채 금리 흐름을 본다.
   - 코인은 고베타 리스크 자산처럼 움직이는 시간이 많으므로 미국 지수와의 관계성을 핵심 입력으로 둔다.

2. 이벤트 환경
   - CPI, FOMC, NFP, PPI, Fed 연설 같은 주요 경제 이벤트를 본다.
   - NVDA, TSLA, AAPL, MSFT, AMZN, META, GOOGL 같은 주요 미국 기업의 실적 발표와 어닝콜을 본다.
   - 트럼프, 일론 머스크, Fed 의장, 규제기관, 거래소 사고, 스테이블코인 디페그 같은 시장 충격 이벤트를 본다.

3. 코인 자체 구조
   - funding rate, open interest, liquidation, basis, long/short ratio, orderbook pressure, 체결 흐름을 본다.
   - 현재는 일부 필드가 스냅샷 schema와 분석 로직에 먼저 자리 잡은 상태이고, 실제 데이터 provider는 추후 연결한다.

4. 정밀 차트 분석
   - 다중 시간봉 추세, pullback/reclaim, ATR 변동성 regime, orderbook pressure를 결합한다.
   - 롱이 유리한 시간대에는 롱 위주, 숏이 유리한 시간대에는 숏 위주로 후보를 제한한다.

## 1. 최고 우선순위 안전 원칙

1. Binance mainnet/live 주문은 금지한다.
   - mainnet URL은 설정 단계에서 차단한다.
   - 실거래 주문 endpoint를 추가하지 않는다.
   - live 모드는 지원하지 않는다.

2. Binance 가상매매/testnet은 허용한다.
   - 현재 허용 URL: `https://demo-fapi.binance.com`
   - 실행 모드: `binance_virtual`
   - 키 환경변수: `BINANCE_TESTNET_API_KEY`, `BINANCE_TESTNET_SECRET_KEY`

3. 모든 주문은 리스크 게이트 뒤에 있어야 한다.
   - `scanner -> signal -> risk -> execution -> review` 흐름을 유지한다.
   - 실행 코드는 `RiskEngine`을 우회하면 안 된다.
   - 주문 수량은 손절 기준 risk budget과 notional cap을 모두 통과해야 한다.

4. scanner, signal, risk, execution, review 로직을 한 파일에 섞지 않는다.
   - 새 기능은 책임에 맞는 패키지에 둔다.
   - 혼합 모듈이 필요해 보이면 먼저 구조를 다시 설계한다.

5. Binance mainnet/live 주문은 어떤 설정이나 플래그로도 활성화할 수 없다.
   - paper: 오프라인 smoke test용
   - binance_virtual: 권장 실행 모드 (Binance Futures testnet)
   - live/mainnet: 영구 차단

## 2. 전체 데이터 흐름

```mermaid
flowchart TD
    A["Config / CLI\nmain.py + config/settings.py"] --> B["Scanner\nengine/scanner"]
    B --> C["Analysis Layer\nengine/analysis"]
    C --> D["Signal Engine\nengine/signal"]
    D --> E["Risk Gate\nengine/risk"]
    E --> F["Execution\nengine/execution"]
    F --> G["Notification\nengine/notify"]
    F --> H["Review Journal\nengine/review + reports"]
    C --> I["TradingView Overlay\ntradingview/*.pine"]
```

현재 단일 실행 경로는 `main.py --once`다.

1. CLI가 `Settings`를 로드한다.
2. scanner가 market snapshot을 만든다.
3. analysis layer가 시장 bias, 이벤트 리스크, 다중 시간봉, 변동성, orderbook을 평가한다.
4. signal engine이 진입 후보를 만든다.
5. executor가 수량을 계산하고 risk engine에 주문 요청을 평가시킨다.
6. risk engine이 허용하면 broker가 paper 또는 Binance virtual 주문을 처리한다.
7. 진입성 상태가 나오면 Telegram 알림을 보낸다.
8. 실행 결과와 요약은 JSONL journal/log에 남긴다.

## 3. 실행 모드

### 3.1 Paper Mode

목적:
- 오프라인 smoke test
- 리스크 게이트 검증
- 주문 로그와 저널 구조 검증
- 실제 네트워크 없이 전략 흐름 확인

파일:
- `config/settings.py`
  - `Settings` dataclass는 `paper` 값을 보존하지만, 런타임 entrypoint의 `load_settings()` 기본값은 `binance_virtual`
  - paper order log path 정의
- `engine/execute/execution/paper_broker.py`
  - in-memory bidirectional paper broker (long/short)
  - 롱·숏 양방향 포지션 회계
  - fee/slippage 반영
  - reduce-only 청산 (롱→sell, 숏→buy)
- `main.py`
  - 현재 paper CLI flag 없음. paper는 lower-level smoke test와 unit test 경로로 유지

현재 한계:
- 실제 Binance 체결 제약, lot size, step size, min notional은 아직 반영하지 않는다.

### 3.2 Binance Virtual Mode

목적:
- Binance USD-M Futures testnet 가상매매 API 주문
- 실제 mainnet 주문 없이 testnet 체결 흐름 검증

파일:
- `config/settings.py`
  - `BINANCE_VIRTUAL_MODE = "binance_virtual"`
  - `BINANCE_VIRTUAL_BASE_URL = "https://demo-fapi.binance.com"`
  - mainnet URL 차단
- `engine/execute/execution/binance_virtual.py`
  - Binance signed request
  - `POST /fapi/v1/marginType`
  - `POST /fapi/v1/leverage`
  - `POST /fapi/v1/order`
  - `FILLED`, `NEW`, `PARTIALLY_FILLED`, `REJECTED` 상태 매핑
  - HTTP/network/API 오류를 rejected로 기록
- `main.py`
  - `load_settings(mode=BINANCE_VIRTUAL_MODE)`로 `binance_virtual`에 고정
  - `--once --no-execute`: scan/signal only
  - `--once`: risk-gated Binance Futures virtual/testnet 실행
- `tests/test_binance_virtual_broker.py`
  - fake client 기반 브로커 테스트

필요 환경변수:
- `BINANCE_TESTNET_API_KEY`
- `BINANCE_TESTNET_SECRET_KEY`

안전 제약:
- `https://fapi.binance.com` 사용 금지
- live mode 없음
- 모든 주문은 `Executor -> RiskEngine -> Broker` 경로만 사용

## 4. 기능별 조직도

## 4.1 Configuration / Runtime

목적:
- 모드, 심볼, 리스크 한도, API URL, 알림 설정을 한 곳에서 관리한다.
- 외부 AI가 새 환경변수를 추가할 때는 반드시 이 섹션을 갱신한다.

파일:
1. `config/settings.py`
   - `Settings` dataclass
   - `load_settings()`
   - `ConfigurationError`
   - paper/binance_virtual mode guard
   - Binance virtual approved URL guard
   - risk config:
     - `default_leverage`
     - `max_leverage`
     - `max_order_notional_pct`
     - `max_risk_per_trade_pct`
     - `max_daily_loss_pct`
     - `max_consecutive_losses`
   - runtime storage:
     - `data_dir`
     - `state_dir`
     - `reports_dir`
   - Telegram config:
     - `TELEGRAM_ENABLED`
     - `TELEGRAM_BOT_TOKEN`
     - `TELEGRAM_CHAT_ID`
     - `TELEGRAM_API_BASE_URL`

2. `main.py`
   - CLI parser
   - health check
   - one-shot scan/signal/execute loop
   - broker selection
   - Telegram notification dispatch
   - trade journal append

3. `README.md`
   - Quick start
   - current scope
   - non-goals

4. `AGENTS.md`
   - 에이전트 작업 규칙
   - 실거래 금지
   - 변경 후 테스트 규칙

## 4.2 Scanner

목적:
- 시장 데이터를 snapshot 형태로 표준화한다.
- 현재는 정적 scanner지만, 미래에는 Binance public futures data, 미국 지수, 경제 이벤트, 뉴스/소셜 이벤트 provider가 여기에 연결된다.

파일:
1. `engine/observe/scanner/market_data.py`
   - `Candle`
   - `MarketSnapshot`
   - `StaticMarketDataClient`
   - 현재 snapshot 필드:
     - `symbol`
     - `mark_price`
     - `funding_rate`
     - `candles_15m`
     - `candles_1h`
     - `open_interest_change_pct`
     - `long_short_ratio`
     - `liquidation_usdt`
     - `basis_pct`
     - `news_sentiment`
     - `event_flags`
     - `orderbook`
     - `us_indices`
     - `macro_events`
     - `earnings_events`
     - `speech_events`
     - `social_events`

현재 방향:
- `StaticMarketDataClient`는 smoke test용으로 유지한다.
- 실제 데이터 provider 추가 시 `MarketSnapshot` schema를 최대한 유지한다.
- 네트워크 오류는 snapshot 생성 실패와 구분해서 기록해야 한다.

미래 추가 후보:
1. `engine/observe/scanner/binance_futures_data.py`
   - klines
   - mark price
   - funding
   - open interest
   - long/short ratio
   - liquidation stream 또는 aggregate liquidation
   - orderbook snapshot

2. `engine/observe/scanner/us_market_data.py`
   - Nasdaq/NDX 또는 QQQ
   - S&P500/SPX 또는 SPY
   - VIX
   - DXY 또는 dollar proxy
   - US10Y yield proxy

3. `engine/observe/scanner/event_data.py`
   - CPI/FOMC/NFP/PPI calendar
   - major earnings calendar
   - speech calendar

4. `engine/observe/scanner/social_news_data.py`
   - Trump/Musk/Fed/regulator headlines
   - market shock keywords
   - social sentiment

## 4.3 Analysis Layer

목적:
- scanner가 만든 raw snapshot을 trade decision에 쓸 수 있는 구조화된 판단으로 바꾼다.
- 여기는 “시장 뇌”에 해당한다.
- signal engine은 가능하면 analysis 결과를 소비하고, 복잡한 macro/event 판단을 중복 구현하지 않는다.

파일:
1. `engine/observe/analysis/technical.py`
   - dependency-free technical primitives
   - `sma`
   - `ema`
   - `ema_series`
   - `rsi`
   - `atr`
   - `rolling_atr_pct`
   - `candle_values`

2. `engine/observe/analysis/multi_timeframe.py`
   - `TimeframeReport`
   - `MultiTimeframeReport`
   - 15m/1h trend scoring
   - verdict:
     - `BULL_ALIGNED`
     - `BULL_PULLBACK`
     - `DEAD_CAT`
     - `BEAR_ALIGNED`
     - `MIXED`
   - 방향:
     - 단기/장기 추세 합의 판단
     - 장기 강세 + 단기 조정이면 pullback 후보
     - 장기 약세면 long 회피

3. `engine/observe/analysis/volatility.py`
   - `VolatilityReport`
   - ATR percentile 기반 volatility zone
   - zone:
     - `quiet`
     - `normal`
     - `elevated`
     - `extreme`
     - `crisis`
   - SL/TP multiplier 산출
   - crisis volatility entry block

4. `engine/observe/analysis/orderbook.py`
   - `OrderbookReport`
   - orderbook imbalance
   - weighted imbalance
   - depth ratio
   - spread bps
   - iceberg detection
   - sweep detection
   - signal:
     - `strong_buy`
     - `buy`
     - `neutral`
     - `sell`
     - `strong_sell`

5. `engine/observe/analysis/event_hierarchy.py`
   - market-impact event severity table
   - event TTL policy
   - event key normalization
   - stale event filter
   - current high-severity examples:
     - `stablecoin_depeg`: 100
     - `exchange_halt`: 95
     - `major_hack`: 90
     - `fomc`: 85
     - `cpi`: 80
     - `powell_speech`: 78
     - `nvda_earnings`: 60
     - `trump_tweet`: 30
     - `musk_tweet`: 30

6. `engine/observe/analysis/events.py`
   - `EventRiskReport`
   - crypto-specific event risk scoring
   - funding spike
   - open interest surge
   - liquidation cluster
   - basis dislocation
   - exchange incident
   - stablecoin depeg
   - major hack
   - regulatory shock
   - gate:
     - `NORMAL`
     - `WATCH`
     - `BLOCK`
   - `engine/observe/analysis/event_hierarchy.py`의 severity를 사용해 FOMC급 이상 이벤트는 stand-down/block 후보로 취급한다.

7. `engine/observe/analysis/market_bias/`
   - `MarketBiasReport`
   - component-based directional posture
   - 입력:
     - `us_indices`
     - `macro_events`
     - `earnings_events`
     - `speech_events`
     - `social_events`
     - `liquidity_context`
     - `volatility_context`
   - 출력:
     - `preferred_side`: `long`, `short`, `neutral`
     - `posture`: `long_favored`, `short_favored`, `two_way`, `stand_down`
     - `block_long`
     - `block_short`
     - score/confidence/reasons/components
     - component별 상세 report
   - 하위 파일:
     - `types.py`: `BiasComponentResult`, `MarketBiasReport`
     - `macro_bias.py`: Nasdaq/S&P/VIX/DXY/금리, CPI/FOMC/NFP/PPI 등 macro 이벤트
     - `earnings_bias.py`: NVDA/TSLA/AAPL/MSFT 등 mega-cap earnings/call
     - `social_bias.py`: Trump/Musk/Fed/regulator speech/social shock
     - `liquidity_bias.py`: funding, OI, liquidation context
     - `volatility_bias.py`: volatility regime context
     - `aggregator.py`: component score weighted aggregation
     - `utils.py`: score/confidence helpers
     - `__init__.py`: public import entrypoint
   - weight 원칙:
     - orderbook처럼 조작 가능성이 큰 입력은 directional bias의 주연으로 쓰지 않는다.
     - social 신호는 weight를 낮게 시작하고 TTL로 stale contamination을 막는다.
   - 현재 long signal에 반영:
     - `short_favored`면 long block
     - `stand_down`이면 양방향 block

8. `engine/observe/analysis/confluence.py`
   - `CryptoAnalysisReport`
   - analysis 통합 판단
   - multi-timeframe, volatility, event risk, market bias, orderbook을 한 결과로 합친다.
   - orderbook score impact는 `MAX_ORDERBOOK_SCORE_IMPACT = 12`로 제한한다.
   - orderbook은 진입 timing/confidence 보조 신호이며, 단독 directional bias가 되면 안 된다.
   - verdict:
     - `BLOCK`
     - `STRONG_LONG`
     - `ALLOW_LONG`
     - `WAIT`
     - `AVOID`
   - 현재 `TrendPullbackSignalEngine`의 주요 gate로 사용된다.

9. `engine/observe/analysis/__init__.py`
   - 외부 import entrypoint
   - 새 analysis module을 추가하면 여기도 갱신한다.

## 4.4 Signal

목적:
- analysis 결과와 chart pattern을 바탕으로 실제 진입 후보를 만든다.
- signal은 주문이 아니다. signal은 risk engine과 execution을 통과해야만 주문이 된다.

파일:
1. `engine/decide/signal/trend_pullback.py`
   - `TradeSignal`
   - `TrendPullbackSignalEngine`
   - 현재 구현:
     - BTC/ETH long-only
     - funding cap
     - 1h EMA20 > EMA50
     - 15m EMA20 pullback 후 reclaim
     - ATR 기반 SL/TP
     - volatility multiplier 적용
     - confluence verdict가 `BLOCK` 또는 `AVOID`면 signal 없음
   - `TradeSignal` 필드:
     - `symbol`
     - `side`
     - `entry_price`
     - `stop_loss`
     - `take_profit_1`
     - `take_profit_2`
     - `reason`
     - `analysis_score`
     - `analysis_verdict`
     - `analysis_reasons`

현재 한계:
- TP2는 signal에 있지만 executor는 현재 TP1만 order request에 전달한다.
- 실제 exchange OCO/bracket order는 아직 없다.

미래 추가 후보:
1. `engine/decide/signal/short_breakdown.py`
   - short-favored macro regime에서만 활성화
   - bear trend + failed reclaim + orderbook sell pressure

2. `engine/decide/signal/event_reaction.py`
   - CPI/FOMC/earnings 결과 이후 방향성 확정 후 진입
   - 발표 직전 stand-down, 발표 후 impulse/fade 분기

3. `engine/decide/signal/range_breakout.py`
   - 미국 지수 동조 + BTC/ETH range breakout

## 4.5 Risk

목적:
- 시스템이 아무리 좋은 signal을 만들더라도 계좌를 망치는 주문을 막는다.
- 모든 execution 전에 반드시 통과해야 한다.

파일:
1. `engine/risk/risk/risk_engine.py`
   - `RiskContext`
   - `RiskDecision`
   - `RiskRejected`
   - `RiskEngine`
   - checks:
     - kill switch
     - approved symbols
     - leverage cap
     - positive equity
     - daily loss limit
     - consecutive loss limit
     - max open positions
     - per-order notional cap
     - stop-loss required
     - long stop below mark price
     - per-trade risk cap
     - reduce-only sell constraint

2. `engine/risk/risk/kill_switch.py`
   - manual/automatic kill switch state
   - `trip(reason)`
   - `reset()`

현재 방향:
- risk는 execution mode와 무관해야 한다.
- Binance virtual이어도 risk check는 동일하다.
- future short support는 별도 short risk cases가 필요하다.

미래 추가 후보:
1. liquidation buffer refinement
2. exchange lot size/min notional validation
3. correlated exposure guard
4. event blackout sizing reduction
5. long/short daily bias exposure limit
6. partial-fill state-aware risk

## 4.6 Execution

목적:
- risk-approved order request를 실제 broker adapter에 전달한다.
- execution coordinator는 risk를 우회하지 않는다.

파일:
1. `engine/execute/execution/base.py`
   - shared models:
     - `OrderSide`
     - `OrderType`
     - `OrderStatus`
     - `OrderRequest`
     - `OrderFill`
     - `OrderResult`
     - `Position`
     - `Broker` protocol
   - 현재 status:
     - `NEW`
     - `FILLED`
     - `PARTIALLY_FILLED`
     - `REJECTED`

2. `engine/execute/execution/executor.py`
   - `ExecutionReport`
   - `Executor`
   - signal -> position size -> `OrderRequest`
   - `RiskEngine.evaluate_order()`
   - broker `submit_order()`
   - non-filled status를 filled로 속이지 않음
   - position sizing:
     - risk budget = equity * `max_risk_per_trade_pct`
     - notional cap = equity * `max_order_notional_pct`
     - min(risk size, notional size)
     - quantity는 8자리 아래 방향 절삭

3. `engine/execute/execution/paper_broker.py`
   - local paper fill
   - fee/slippage
   - 롱·숏 양방향 accounting
   - JSONL paper order log

4. `engine/execute/execution/binance_virtual.py`
   - Binance testnet signed client
   - margin type setup
   - leverage setup
   - market order
   - status mapping
   - raw response logging
   - local position mirror

5. `engine/execute/execution/__init__.py`
   - execution package marker

현재 한계:
- actual Binance account balance fetch 없음
- exchange filters 없음
- reduce-only TP/SL order 자동 등록 없음
- partial fill follow-up poller 없음

미래 추가 후보:
1. `engine/execute/execution/binance_filters.py`
   - lot size
   - step size
   - min notional
   - tick size

2. `engine/execute/execution/bracket_orders.py`
   - stop market
   - take profit market
   - reduce-only exits

3. `engine/execute/execution/fill_poller.py`
   - `NEW`/`PARTIALLY_FILLED` 추적
   - timeout cancel
   - stuck order handling

## 4.7 Runtime State

목적:
- 실시간 판단만 강하고 이전 상태를 잊는 구조를 막는다.
- partial fill, stop 이동, 연속 손절, cooldown, regime flip-flop을 장기적으로 추적할 기반이다.
- 현재는 JSON-backed store 골격이며, 실행 루프와 완전 결합은 다음 단계에서 진행한다.

파일:
1. `engine/infra/state/position_state.py`
   - `PositionRecord`
   - `PositionStateStore`
   - active position, average entry, SL/TP, realized PnL, stop moved 여부 저장

2. `engine/infra/state/exposure_state.py`
   - `ExposureRecord`
   - `ExposureStateStore`
   - symbol별 notional/risk exposure 저장
   - `total_notional()`
   - `total_risk()`

3. `engine/infra/state/cooldown_state.py`
   - `CooldownRecord`
   - `CooldownStateStore`
   - 연속 손실, 반복 rejection, revenge entry 방지용 cooldown 저장

4. `engine/infra/state/regime_state.py`
   - `RegimeRecord`
   - `RegimeStateStore`
   - 기본 minimum regime duration 15분 정책
   - market bias/regime이 몇 분 단위로 흔들리는 것을 방지

5. `engine/infra/state/session_state.py`
   - `SessionRecord`
   - `SessionStateStore`
   - run id, mode, heartbeat 저장

6. `engine/infra/state/__init__.py`
   - state package public exports

저장 위치:
- 기본 위치는 `config/settings.py`의 `state_dir = data/state`다.
- 외부 AI가 state 파일을 추가하면 이 섹션과 source map을 같이 갱신한다.

현재 한계:
- 아직 `main.py` runtime loop에 모든 store가 연결되지는 않았다.
- Binance virtual partial-fill reconciliation은 다음 단계에서 연결한다.

## 4.8 Notification

목적:
- 진입 이벤트를 사람이 즉시 확인할 수 있게 한다.
- 현재는 Telegram entry alert만 있다.

파일:
1. `engine/infra/notify/telegram.py`
   - `TelegramNotifier`
   - `NotificationResult`
   - Telegram `sendMessage`
   - HTML parse mode
   - credentials 없으면 no-op skip
   - HTTP/network/API 오류를 execution 실패로 전파하지 않음

2. `engine/infra/notify/__init__.py`
   - notification package entrypoint

연결 위치:
- `main.py`
  - `run_once()`에서 execution report가 `filled`, `new`, `partially_filled`면 Telegram alert를 시도한다.

환경변수:
- `TELEGRAM_ENABLED`
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`
- `TELEGRAM_API_BASE_URL`

미래 추가 후보:
1. 진입 수량, 리스크 금액, market bias breakdown 추가
2. SL/TP 체결 알림
3. risk rejection 알림
4. daily summary 알림
5. Telegram command bot

## 4.9 TradingView

목적:
- 사람 눈으로 차트 위에서 롱/숏 후보와 stand-down 상태를 볼 수 있게 한다.
- Pine Script는 봇의 실제 체결 로그를 직접 읽지 못하므로 현재는 “봇 판단을 미러링하는 indicator”다.

파일:
1. `tradingview/crypto_project_macro_bias.pine`
   - Pine Script v6
   - EMA20/EMA50
   - higher timeframe EMA trend
   - RSI
   - ATR SL/TP guide
   - Nasdaq/S&P/VIX proxy input
   - manual market bias input:
     - `Auto`
     - `Long favored`
     - `Short favored`
     - `Stand down`
     - `Neutral`
   - chart markers:
     - `LONG`
     - `SHORT`
     - `NO TRADE`
   - alertcondition:
     - `CRYPTO PROJECT LONG`
     - `CRYPTO PROJECT SHORT`
     - `CRYPTO PROJECT STAND DOWN`

현재 한계:
- 실체결 마커가 아니다.
- 경제 이벤트나 트위터 이벤트는 수동 bias input으로 반영한다.
- 봇의 confluence report와 1:1 동기화는 아직 없다.

미래 추가 후보:
1. TradingView webhook 수신 서버
2. 봇 signal -> TradingView alert message schema 통일
3. Pine strategy version for visual backtest
4. external bias 값을 TradingView에서 수동으로 빠르게 바꾸는 preset

## 4.10 Review / Logs

목적:
- 시스템 판단과 실행 결과를 재검토할 수 있게 남긴다.
- 외부 AI가 성능을 분석할 때 가장 먼저 봐야 할 기록이다.

파일:
1. `engine/learn/review/trade_journal.py`
   - JSONL journal
   - `append_event(event_type, payload)`
   - `read_events()`

2. `reports/trade_journal.jsonl`
   - `paper_once`
   - `binance_virtual_once`
   - run summary
   - executions
   - notifications

3. `reports/paper_orders.jsonl`
   - paper order raw records

4. `reports/binance_virtual_orders.jsonl`
   - Binance virtual/testnet order records
   - raw Binance response 포함 예정

미래 추가 후보:
1. structured analysis report per symbol
2. rejected signal log
3. market bias history
4. daily performance summary
5. replay/backtest dataset export

## 4.11 Backtest / Replay

목적:
- live snapshot과 historical replay/backtest가 같은 schema를 쓰도록 고정한다.
- 실전과 백테스트 입력 구조가 갈라지면서 검증 신뢰도가 무너지는 것을 막는다.

파일:
1. `engine/infra/backtest/replay.py`
   - `ReplayFrame`
   - `ReplayResult`
   - `SnapshotReplayRunner`
   - `MarketSnapshot`을 그대로 받아 live signal path인 `TrendPullbackSignalEngine`으로 통과시킨다.
   - optional journal hook으로 replay completion event를 남길 수 있다.

2. `engine/infra/backtest/__init__.py`
   - replay public exports

원칙:
- live, replay, backtest 모두 `engine/observe/scanner/market_data.py`의 `MarketSnapshot` schema를 공유한다.
- backtest-only snapshot field를 만들지 않는다.
- indicator timing 차이를 만들 수 있는 ad hoc 변환은 금지한다.

현재 한계:
- historical data loader는 아직 없다.
- replay는 주문 실행이 아니라 signal path 검증에 집중한다.

## 4.12 Tests

목적:
- 안전장치와 인터페이스가 깨지지 않게 고정한다.
- 외부 AI가 코드 변경 후 반드시 실행해야 하는 검증이다.

파일:
1. `tests/test_settings.py`
   - mode validation
   - Binance mainnet URL rejection
   - Telegram API URL validation
   - risk config validation

2. `tests/test_main_cli.py`
   - health command
   - once command
   - paper execute flag
   - binance virtual mode guard

3. `tests/test_paper_broker.py`
   - paper fill
   - leverage rejection
   - reduce-only close

4. `tests/test_binance_virtual_broker.py`
   - fake Binance client
   - margin/leverage/order call sequence
   - partial fill status
   - reduce-only sell rejection

5. `tests/test_executor.py`
   - stop-loss based sizing
   - invalid stop block
   - quantity floor at notional boundary

6. `tests/test_risk_engine.py`
   - small long allow
   - leverage block
   - kill switch block
   - position count block
   - stop-loss required
   - per-trade risk cap

7. `tests/test_analysis.py`
   - confluence allow/block
   - event risk
   - orderbook pressure
   - SL/TP multiplier
   - market bias long/short/stand-down

8. `tests/test_market_bias_components.py`
   - market bias component report
   - stale social event TTL
   - FOMC severity block
   - orderbook auxiliary weight cap

9. `tests/test_state_and_replay.py`
   - position/exposure state round trip
   - cooldown expiration
   - regime minimum duration
   - replay runner uses live `MarketSnapshot`

10. `tests/test_telegram_notifier.py`
   - no credentials skip
   - Telegram payload formatting
   - API failure handling

11. `tests/test_tradingview_pine.py`
   - Pine v6 marker/alert presence
   - manual market bias input

검증 명령:

```bash
python3 -m py_compile main.py config/settings.py engine/**/*.py tests/*.py
python3 -m pytest tests/ -q
python3 main.py --health
python3 main.py --once --no-execute
```

주의:
- `engine/**/*.py` glob은 shell에 따라 다르게 동작할 수 있다. 필요하면 `rg --files engine tests | rg '\.py$'`로 목록을 확인해서 직접 넘긴다.

## 5. 현재 구현된 전략 원리

## 5.1 Long 후보 생성 원리

현재 live candidate는 `TrendPullbackSignalEngine` 하나다.

조건:
1. symbol이 BTCUSDT 또는 ETHUSDT여야 한다.
2. confluence verdict가 `BLOCK`, `AVOID`가 아니어야 한다.
3. funding rate가 `max_funding_rate` 이하이어야 한다.
4. 1h EMA20이 EMA50 위에 있어야 한다.
5. 15m 이전 봉이 EMA20 근처로 눌렸다가 현재 봉이 EMA20과 이전 고가를 회복해야 한다.
6. ATR 기반 stop loss와 take profit이 계산되어야 한다.
7. volatility multiplier로 SL/TP 거리를 조정한다.
8. risk engine에서 stop, notional, leverage, position count, loss limits를 통과해야 한다.

## 5.2 Long 차단 원리

Long signal은 다음 경우 차단된다.

1. market bias가 `stand_down`
   - 고위험 경제지표 발표 직전/직후
   - critical social/speech shock

2. market bias가 강한 `short_favored`
   - Nasdaq/S&P 하락
   - VIX 급등
   - 달러/금리 shock
   - 부정적 빅테크 어닝/어닝콜
   - 트럼프/일론/규제기관 등 risk-off 발언

3. event risk가 `BLOCK`
   - exchange incident
   - stablecoin depeg
   - major hack
   - regulatory shock

4. volatility가 crisis이고 ATR%가 과도함

5. orderbook이 strong sell pressure

6. risk engine rejection
   - stop-loss 없음
   - per-trade risk 초과
   - leverage 초과
   - max positions 초과
   - kill switch active

## 5.3 Short 후보 방향

현재 short는 분석 레이어에서만 존재한다.

현재 가능한 것:
- `MarketBiasReport.preferred_side == "short"`
- `MarketBiasReport.block_long == True`
- `CryptoAnalysisReport.verdict == "BLOCK"` with reason `market bias favors short`

아직 없는 것:
- short signal engine
- short order request
- short-specific risk gate
- short paper accounting
- short Binance virtual order execution
- short Telegram message distinction beyond signal side

short를 열기 전 필수 작업:
1. `OrderRequest`와 `Position`이 short accounting을 안전하게 표현할 수 있어야 한다.
2. paper broker가 short open/cover를 처리해야 한다.
3. Binance virtual broker가 reduce-only cover와 short entry를 구분해야 한다.
4. risk engine이 short stop-loss가 entry 위에 있는지 검증해야 한다.
5. liquidation buffer, leverage cap, isolated margin, reduce-only exit 테스트가 있어야 한다.

## 6. 외부 데이터 공급자 로드맵

## 6.1 Binance Futures Public Data

목적:
- 코인 자체 시장 구조를 실시간/준실시간으로 넣는다.

예정 파일:
- `engine/observe/scanner/binance_futures_data.py`

예정 기능:
1. klines:
   - 15m
   - 1h
   - 4h 후보
2. mark price
3. funding rate
4. open interest
5. top trader long/short ratio
6. global long/short ratio
7. liquidation data
8. orderbook snapshot
9. exchange filters

출력:
- `MarketSnapshot`

오류 정책:
- 네트워크 실패는 해당 snapshot을 invalid 또는 partial로 표시한다.
- 오래된 데이터는 stale로 표시한다.
- silent fallback은 금지한다. fallback을 하면 reason을 남긴다.

## 6.2 US Market Data

목적:
- 코인 선물의 risk-on/risk-off 방향성을 잡는다.

예정 파일:
- `engine/observe/scanner/us_market_data.py`

입력 후보:
1. Nasdaq:
   - NDX
   - QQQ
   - NQ futures 후보
2. S&P 500:
   - SPX
   - SPY
   - ES futures 후보
3. VIX
4. DXY or dollar proxy
5. US10Y yield
6. mega-cap basket:
   - NVDA
   - TSLA
   - AAPL
   - MSFT
   - AMZN
   - META
   - GOOGL

출력:
- `snapshot.us_indices`
- `snapshot.earnings_events`

## 6.3 Economic Calendar

목적:
- 발표 전 stand-down
- 발표 후 surprise 방향성 반영

예정 파일:
- `engine/observe/scanner/economic_calendar.py`

이벤트:
1. CPI
2. PPI
3. FOMC
4. Fed Chair speech
5. NFP
6. unemployment
7. retail sales
8. GDP
9. ISM PMI

출력:
- `snapshot.macro_events`

macro event schema 예시:

```python
{
    "name": "US CPI",
    "impact": 5,
    "minutes_to_release": 20,
    "direction": "risk_off",
    "surprise_score": 1.2,
}
```

정책:
- 발표 60분 전부터 15분 후까지는 impact 4 이상이면 기본 stand-down 후보.
- 실제 발표 후에는 direction/surprise 기반 bias를 산출한다.

## 6.4 Earnings / Earnings Call

목적:
- 빅테크 실적이 risk assets와 crypto에 주는 영향을 반영한다.

예정 파일:
- `engine/observe/scanner/earnings_events.py`

대상:
- NVDA
- TSLA
- AAPL
- MSFT
- AMZN
- META
- GOOGL/GOOG
- AMD
- COIN
- MSTR

출력:
- `snapshot.earnings_events`

event schema 예시:

```python
{
    "ticker": "NVDA",
    "tier": "mega_tech",
    "direction": "risk_on",
    "sentiment": 0.8,
}
```

정책:
- 발표 직전은 stand-down 또는 size reduction.
- 발표 후 conference call tone이 확정되면 risk-on/risk-off로 반영한다.

## 6.5 Speech / Social / News Shock

목적:
- 트럼프, 일론 머스크, Fed, SEC, CFTC, Binance/Coinbase 관련 발언을 반영한다.

예정 파일:
- `engine/observe/scanner/social_news_events.py`

출력:
- `snapshot.speech_events`
- `snapshot.social_events`
- `snapshot.event_flags`

social event schema 예시:

```python
{
    "author": "Elon Musk",
    "topic": "crypto",
    "direction": "risk_off",
    "impact": 4,
    "sentiment": -0.8,
}
```

critical flags:
- `exchange_incident`
- `exchange_halt`
- `systemic_risk`
- `stablecoin_depeg`
- `major_hack`
- `regulatory_ban`

정책:
- 소셜 신호는 오탐이 많으므로 기본 weight는 낮게 시작한다.
- 단, stablecoin depeg, exchange halt, major hack은 즉시 stand-down/block.

## 7. 파일 책임 경계

아래 규칙은 외부 AI가 코드를 수정할 때 반드시 지킨다.

1. `engine/observe/scanner/*`
   - 데이터 수집/정규화만 한다.
   - 주문하지 않는다.
   - 리스크 판단하지 않는다.

2. `engine/observe/analysis/*`
   - 판단/점수화/방향성 bias를 만든다.
   - 주문하지 않는다.
   - API key를 직접 다루지 않는다.

3. `engine/decide/signal/*`
   - trade candidate를 만든다.
   - 주문하지 않는다.
   - risk rejection을 대신하지 않는다.

4. `engine/risk/risk/*`
   - 주문 허용/거절 판단만 한다.
   - exchange API를 호출하지 않는다.

5. `engine/execute/execution/*`
   - 주문 요청과 broker adapter만 담당한다.
   - risk engine을 우회하지 않는다.
   - live/mainnet 주문을 추가하지 않는다.

6. `engine/infra/notify/*`
   - 알림 전송만 한다.
   - 주문 성공/실패 판단을 바꾸지 않는다.

7. `engine/learn/review/*`
   - 로그와 회고 데이터만 다룬다.

8. `tradingview/*`
   - 차트 시각화/alertcondition만 담당한다.
   - Python 실행 로직과 직접 결합하지 않는다.

9. `tests/*`
   - 새 기능마다 최소 하나 이상의 안전 테스트를 둔다.

## 8. 외부 AI 작업 체크리스트

외부 AI가 이 프로젝트를 수정하기 전:

1. 이 파일을 먼저 읽는다.
2. `AGENTS.md`를 읽는다.
3. 관련 모듈을 `rg`로 검색한다.
4. 수정할 책임 영역을 정한다.
5. live/mainnet 주문 경로를 추가하지 않는지 확인한다.
6. risk gate를 우회하지 않는지 확인한다.
7. 기존 tests를 확인한다.

수정 후:

1. Python 파일을 바꿨으면 `python3 -m py_compile`을 실행한다.
2. 관련 unit test를 실행한다.
3. 가능하면 `python3 -m pytest tests/ -q`를 실행한다.
4. execution behavior가 바뀌면 paper order log를 확인한다.
5. risk behavior가 바뀌면 rejection case를 테스트한다.
6. 이 문서를 업데이트한다.

## 9. 현재 CLI 명령 지도

Health:

```bash
python3 main.py --health
```

Scan/signal only:

```bash
python3 main.py --once --no-execute
```

Binance virtual/testnet execution:

```bash
export BINANCE_TESTNET_API_KEY=...
export BINANCE_TESTNET_SECRET_KEY=...
python3 main.py --once
```

Telegram entry alerts:

```bash
export TELEGRAM_BOT_TOKEN=...
export TELEGRAM_CHAT_ID=...
```

Tests:

```bash
python3 -m pytest tests/ -q
```

## 10. Current Source Map

```text
CRYPTO_PROJECT/
  AGENTS.md
  README.md
  docs/
    SYSTEM_ARCHITECTURE.md
  config/
    settings.py
  engine/
    scanner/
      market_data.py
    analysis/
      technical.py
      multi_timeframe.py
      volatility.py
      orderbook.py
      events.py
      event_hierarchy.py
      market_bias/
        __init__.py
        aggregator.py
        earnings_bias.py
        liquidity_bias.py
        macro_bias.py
        social_bias.py
        types.py
        utils.py
        volatility_bias.py
      confluence.py
    signal/
      trend_pullback.py
    risk/
      risk_engine.py
      kill_switch.py
    execution/
      base.py
      executor.py
      paper_broker.py
      binance_virtual.py
    state/
      __init__.py
      cooldown_state.py
      exposure_state.py
      position_state.py
      regime_state.py
      session_state.py
    notify/
      telegram.py
    review/
      trade_journal.py
    backtest/
      __init__.py
      replay.py
  tradingview/
    crypto_project_macro_bias.pine
  tests/
    test_analysis.py
    test_binance_virtual_broker.py
    test_executor.py
    test_main_cli.py
    test_market_bias_components.py
    test_paper_broker.py
    test_risk_engine.py
    test_settings.py
    test_state_and_replay.py
    test_telegram_notifier.py
    test_tradingview_pine.py
  reports/
    binance_virtual_orders.jsonl
    paper_orders.jsonl
    trade_journal.jsonl
  data/
    state/
```

## 11. Update Policy

이 파일은 프로젝트의 “처음과 끝까지 같이 가는 문서”다.

다음 변경이 생기면 반드시 업데이트한다.

1. 새 패키지나 새 모듈 추가
2. 새 실행 모드 추가
3. Binance API endpoint 추가
4. risk rule 추가/변경
5. signal strategy 추가/변경
6. market bias/event schema 변경
7. Telegram/TradingView 연동 방식 변경
8. 새로운 report/log 파일 추가
9. 테스트 구조 변경
10. live/mainnet 관련 안전 정책 변경

문서 갱신 원칙:
- 코드 경로를 정확히 적는다.
- 목적과 책임을 짧게 적는다.
- 입력과 출력을 적는다.
- 안전상 중요한 제약을 적는다.
- 아직 미구현인 것은 명확히 “미래 후보”로 표시한다.

## 12. Structure & Risk Audit 반영 현황

2026-05-15 구조 감사에서 지적된 장기 리스크에 대해 현재 반영한 항목:

1. Market Bias component split
   - `engine/observe/analysis/market_bias/` 패키지로 분리했다.
   - macro, earnings, social/speech, liquidity, volatility를 독립 component로 평가한다.
   - `aggregator.py`가 weighted score, preferred side, posture, block flags를 만든다.

2. Event Priority Hierarchy + TTL
   - `engine/observe/analysis/event_hierarchy.py`에 severity와 TTL 정책을 둔다.
   - stale timestamp가 있는 social/event 입력은 TTL 이후 bias에서 제외한다.
   - FOMC급 이상 severity는 event risk block 후보가 된다.

3. State Persistence Layer
   - `engine/infra/state/`에 position, exposure, cooldown, regime, session store를 추가했다.
   - `RegimeStateStore`는 기본 15분 minimum duration으로 flip-flop을 줄인다.

4. Replay Architecture
   - `engine/infra/backtest/replay.py`는 live `MarketSnapshot` schema를 그대로 사용한다.
   - backtest 전용 snapshot schema를 만들지 않는 것을 원칙으로 한다.

5. Orderbook Weight 제한
   - `engine/observe/analysis/confluence.py`의 `MAX_ORDERBOOK_SCORE_IMPACT = 12`.
   - orderbook은 timing/confidence 보조 신호이며 단독 directional bias가 아니다.

다음 우선순위:
1. 실제 Binance Futures public data provider
2. `MarketSnapshot` stale/partial/error metadata 강화
3. state store와 execution/reconciliation loop 결합
4. Binance exchange filters (`step size`, `tick size`, `min qty`, `min notional`)
5. Telegram alert에 bias/reason/risk breakdown 추가
