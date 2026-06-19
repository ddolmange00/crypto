# CRYPTO_PROJECT 참고자료 100선

> 출처: 주인님 큐레이션 (2026-05-16)
> 우선순위: 1~30번이 최우선
> 용도: 봇 구현 시 참조, 미구현 항목 단계적 흡수

## 구현 상태 범례
- ✅ **구현 완료** — 코드/모듈로 반영됨
- ⚠️ **부분 구현** — 일부만 반영, 강화 여지 있음
- ❌ **미구현** — 향후 작업 후보
- 📚 **참고만** — 봇 직접 구현 대상은 아니나 설계 참고

---

## A. Binance / 실행 API / Testnet

| # | 자료 | 상태 | 매핑 |
|---|---|---|---|
| 1 | Binance USD-M Futures WebSocket API — 실시간 주문/연결 구조 | ✅ | `binance_ws_client.py` (Step 18) — markPrice + aggTrade + 자동 재연결 |
| 2 | Binance Open Interest API — OI 수집용 | ✅ | `binance_live_client.py` 내 OI 수집 |
| 3 | Binance Futures Demo Trading 가이드 — 모의투자/testnet | ✅ | `engine/execute/execution/binance_virtual.py` |
| 4 | Binance API 메인 문서 — API 키/거래 연결 개요 | ✅ | `binance_virtual.py`, `.env`로 키 관리 |
| 5 | Binance Futures Change Log — API 변경 추적 | 📚 | 운영 시 수동 점검 |
| 6 | Binance Futures WebSocket 업그레이드 공지 | ✅ | `binance_ws_client.py` (Step 18) |
| 7 | CCXT Binance 문서 — 멀티거래소 라우터 후보 | ❌ | 현재 Binance only. 향후 다거래소 시 도입 후보 |
| 8 | CCXT Manual — exchange abstraction 설계 참고 | 📚 | 추상화 레이어 설계 시 참조 |
| 9 | python-binance Futures 기능 목록 | ✅ | `binance_ws_client.py` 자체 구현으로 대체 (Step 18) |
| 10 | Binance Delivery Testnet Signed Endpoint 예시 | ✅ | `binance_virtual.py` 서명 로직 |

## B. 데이터 / 리서치 인프라

| # | 자료 | 상태 | 매핑 |
|---|---|---|---|
| 11 | Tardis Binance USDS-M Futures 데이터 (2019~) | 📚 | 백테스트 데이터는 Binance public API 사용 중. 장기 hist 필요 시 |
| 12 | Kaiko — 기관용 크립토 데이터/인덱스 | 📚 | 유료. 현재 무료 데이터로 충분 |
| 13 | CoinMarketCap — 코인 가격/시총 | ✅ | CoinGecko로 대체 (`coingecko_client.py`, Step 5) |
| 14 | Crypto.com Price Data — 보조 시장 데이터 | 📚 | 보조용 |

## C. 백테스트 / 봇 프레임워크

| # | 자료 | 상태 | 매핑 |
|---|---|---|---|
| 15 | vectorbt 공식 문서 — 대량 시그널 테스트 | 📚 | 자체 `engine/infra/backtest/` 사용. 파라미터 sweep 필요 시 도입 후보 |
| 16 | vectorbt GitHub — 병렬 백테스트 | 📚 | 위와 동일 |
| 17 | vectorbt fundamentals — 벡터화 백테스트 | 📚 | 위와 동일 |
| 18 | Freqtrade 공식 문서 — 코인봇 구조 | 📚 | 자체 구조 사용. 텔레그램 제어/로깅 참고 가능 |
| (김프 보조) | Upbit KRW + USD/KRW 환율 | ✅ | `cross_exchange.py` (Step 17) — 한국 시장 과열/패닉 감지 |
| 19 | Freqtrade GitHub | 📚 | 전략 샘플 참고 |
| 20 | Freqtrade Backtesting | 📚 | 백테스트 방식 비교 |
| 21 | Freqtrade Exchange-specific Notes | 📚 | 거래소 예외 처리 |
| 22 | Freqtrade Bot Basics | 📚 | 운영 구조 |
| 23 | Backtrader 공식 문서 | 📚 | 자체 구현 사용 |
| 24 | Backtrader Introduction | 📚 | — |
| 25 | Backtrader Quickstart | 📚 | — |

## D. Perpetual Futures / Funding / Basis

| # | 자료 | 상태 | 매핑 |
|---|---|---|---|
| 26 | Perpetual Futures Pricing 논문 | 📚 | funding 이론 |
| 27 | Fundamentals of Perpetual Futures | ✅ | `funding_flow.py` + `funding_contrarian_signal.py` (Step 19b) |
| 28 | Fundamentals of Cryptocurrency Perpetual Futures and Swaps | 📚 | perp/spot spread 이해 |
| 29 | Funding Rate Mechanism in Perpetual Futures | ✅ | `funding_contrarian_signal.py` feedback rule (Step 19b) |
| 30 | Cryptocurrency Perpetual Futures and Swaps review | 📚 | 리뷰 |
| 31 | Interest Rate Components in Perpetual Futures Funding | 📚 | funding 분해 |
| 32 | Temporal Dynamics of Microstructure in Funding Rates | 📚 | 거래소별 funding 변화 |

## E. Microstructure / Order Flow / Orderbook

| # | 자료 | 상태 | 매핑 |
|---|---|---|---|
| 33 | Microstructure and Market Dynamics in Crypto Markets | ✅ | `orderbook.py` + `order_flow.py` (Step 13) |
| 34 | Microstructure (peer-reviewed) | 📚 | 위와 동일 |
| 35 | Explainable Patterns in Crypto Microstructure (OFI, spread, depth) | ❌ | OFI 모듈 미구현. 신규 후보 |
| 36 | Order Flow and Crypto Returns | ❌ | OFI 시그널 후보 |
| 37 | Order Flow and Crypto Returns PDF | ❌ | 위와 동일 |
| 38 | Modelling Crypto Asset Order-Flow Imbalance | ❌ | OFI 모델 |
| 39 | Nowcasting Bitcoin Crash Risk with Order Imbalance | ❌ | crash risk 감지 후보 (kill switch 보강) |
| 40 | Hawkes-based Cryptocurrency Forecasting via LOB | ❌ | 고도화 후보 |
| 41 | Order Book Asymmetry on Crypto Prices (Binance futures) | ❌ | orderbook asymmetry 시그널 후보 |
| 42 | Bitcoin Multivariate Orderbook Features | ❌ | LOB 기반 단기 예측 후보 |

## F. Momentum / Reversal / Intraday

| # | 자료 | 상태 | 매핑 |
|---|---|---|---|
| 43 | Intraday Return Predictability in Crypto Markets | ⚠️ | `intraday_pattern.py` 세션 분류 (Step 14). 통계 학습은 향후 |
| 44 | Intraday Return Predictability PDF | ⚠️ | 위 |
| 45 | Bitcoin Intraday Time Series Momentum | ⚠️ | 위 — Step 14 흡수 |
| 46 | Bitcoin Intraday Time-Series Momentum PDF | ⚠️ | 위 |
| 47 | High Frequency Momentum Trading with Crypto | ⚠️ | `momentum_burst_signal.py` (Step 6) + Step 14 결합 |
| 48 | Cryptocurrency Momentum and Reversal | ⚠️ | Step 6/14 |
| 49 | Impact of Size and Volume on Crypto Momentum and Reversal | 📚 | 시총별 차이 |
| 50 | Intraday Return Curves of Bitcoin | ⚠️ | Step 14 단순 분류만, 곡선 학습은 향후 |
| 51 | Practical Applications of Crypto Momentum and Reversal | 📚 | 실전 |

## G. Volatility / Futures Dynamics / Liquidation

| # | 자료 | 상태 | 매핑 |
|---|---|---|---|
| 52 | High-frequency Dynamics of Bitcoin Futures | 📚 | 고빈도 동학 |
| 53 | Stylized Facts of High-Frequency BTC Time Series | 📚 | 변동성 특성 |
| 54 | Anatomy of a Crypto Cascade | ✅ | `liquidation_recover.py` + `liquidation_map.py` (Step 13) |
| 55 | Anatomy of Oct 10–11 2025 Liquidation Cascade | ✅ | `liquidation_map.py` (Step 13) |
| 56 | Liquidation Mechanisms in DeFi | 📚 | DeFi 관점 |
| 57 | FalconX Liquidation Cascade 분석 | 📚 | 실전 해석 |

## H. Macro / Risk-on Risk-off / 시장 환경

| # | 자료 | 상태 | 매핑 |
|---|---|---|---|
| 58 | Cryptocurrency Markets Microstructure (BTC vs 미국장 시간) | ✅ | `intraday_pattern.py` + `session_risk_schedule.py` (Step 14) |
| 59 | Intraday Return Predictability (FOMC, liquidity, jump) | ✅ | `intraday_pattern.py` + `event_calendar_client.py` |
| 60 | Hong Kong Inverse Bitcoin ETF 기사 | 📚 | 변동성/ETF 구조 |
| 61 | Understanding Cryptocurrency Futures | 📚 | 선물/레버리지 개요 |
| 62 | MicroStrategy’s Secret Sauce Is Volatility, Not Bitcoin | 📚 | crypto-linked equity |

## I. 리스크 관리 / 포지션 사이징

| # | 자료 | 상태 | 매핑 |
|---|---|---|---|
| 63 | Gainium Position Sizing Calculator | ✅ | `risk_engine.py` 손절 기반 사이징 (risk_pct × balance / SL distance) |
| 64 | Position Sizing Strategies (fixed %, Kelly) | ✅ | `kelly.py` 헬퍼 (Step 19b). 운영 시 적용 옵션 |
| 65 | Crypto Trading Risk Management Basics | ✅ | `risk_engine.py` 기본 |
| 66 | Crypto Bot Risk Management 2026 (circuit breaker) | ✅ | `kill_switch.py` |
| 67 | Essential Risk Management Tips | ✅ | `risk_engine.py` 단일 한도 |
| 68 | Risk Management Rules | ✅ | capital preservation 적용 |

## J. 자동매매 시스템 설계 참고

| # | 자료 | 상태 | 매핑 |
|---|---|---|---|
| 69 | Development of Crypto Bot Report (dry-run, Telegram) | ✅ | paper/binance_virtual + `bot.py` Telegram |
| 70 | Trading Bot Based on Smart Price Action | ✅ | `reversal_candle.py` 확장 (해머/도지/엔걸핑/스타/핀바/인사이드바) Step 19b |
| 71 | Adaptive Trading Strategies for Crypto | ✅ | `engine/observe/analysis/regime.py` (Step 11) |
| 72 | Freqtrade Strategies Repository | 📚 | 전략 샘플 |
| 73 | Backtrader Guide | 📚 | — |
| 74 | CryptoDataDownload + Backtrader | 📚 | — |
| 75 | Alpaca VectorBT Introduction | 📚 | — |

## K. 기술적 분석 / 시그널 보조

| # | 자료 | 상태 | 매핑 |
|---|---|---|---|
| 76 | Doji Candle Pattern (보조 신호로만) | ✅ | `reversal_candle.py` 도지+핀바+인사이드바 (Step 19b) |
| 77 | Bollinger Band Squeeze 자료 | ✅ | `volatility_contraction.py` + `indicators.py` |
| 78 | ATR Position Sizing 자료 | ✅ | `technical.py` wilder_atr + `risk_engine.py` |
| 79 | VWAP Reclaim 자료 | ✅ | `vwap.py` + `vwap_reclaim_signal.py` (Step 15) |
| 80 | RSI Regime Filter (단순 과매수/과매도 X) | ✅ | `divergence.py` + `regime.py` 결합 (Step 11) |
| 81 | ADX Trend Strength | ✅ | `indicators.py adx()` + `regime.py` (Step 11) |
| 82 | Volume Profile (지지/저항 zone) | ✅ | `volume_profile.py` POC/VAH/VAL (Step 10, 정보 표시) |
| 83 | Market Profile (value area) | ⚠️ | `volume_profile.py` POC/VAH/VAL로 부분 흡수 (Step 10) |
| 84 | Donchian Channel (breakout/retest) | ✅ | `tp_policy.py` Donchian trailing (Step 12). breakout 시그널은 향후 |
| 85 | SuperTrend (trailing stop) | ❌ | Step 12 TP trailing에 도입 후보 |

## L. 이벤트 / 뉴스 / 소셜

| # | 자료 | 상태 | 매핑 |
|---|---|---|---|
| 86 | Consensus Miami 2026 기사 (stablecoin/security) | 📚 | 이벤트 흐름 |
| 87 | Crypto Stocks + Clarity Act 기사 | 📚 | 규제 영향 |
| (PDF §3.2) | 일목균형표 9요소 | ✅ | `ichimoku.py` (Step 8) |
| 88 | Coinbase/Hyperliquid CEX/DEX 유동성 | 📚 | — |
| 89 | SEC/CFTC 규제 뉴스 모니터링 | ✅ | `social_monitor_client.py` SEC 키워드 11개 추가 (Step 19b) |
| 90 | Fed speech calendar (stand-down window) | ✅ | `social_monitor_client.py` Fed 키워드 9개 (Step 19b) + 기존 event_calendar |
| 91 | Economic calendar (CPI/FOMC/NFP/PPI) | ✅ | `event_calendar_client.py` |
| 92 | Earnings calendar (NVDA/TSLA/COIN/MSTR) | ✅ | `earnings_calendar_client.py` |
| 93 | Stablecoin depeg monitoring | ✅ | `stablecoin_monitor.py` (Step 16). 1%/2% 임계, KillSwitch 자동 |
| 94 | Exchange incident monitoring | ✅ | `exchange_incident_monitor.py` (Step 16). latency + 공지 키워드 |

## M. 추가로 찾아볼 고급 주제

| # | 자료 | 상태 | 매핑 |
|---|---|---|---|
| 95 | CVD / Cumulative Volume Delta | ✅ | `order_flow.py` + `cvd_divergence_signal.py` (Step 13). 간이 캔들 기반 |
| 96 | Footprint chart / cluster volume | ⚠️ | `order_flow.py` 간이 흡수 (실 tick은 Step 18) |
| 97 | Liquidation heatmap | ✅ | `liquidation_map.py` (Step 13). 레버리지 zone 추정 |
| 98 | Basis trade / cash-and-carry | ✅ | `basis_monitor.py` (Step 17). perp/spot basis %, daily_bias 가산 |
| 99 | Cross-exchange premium (Binance vs Coinbase/Kraken) | ✅ | `cross_exchange.py` (Step 17). Binance/Coinbase/Upbit + 김프 |
| 100 | Regime-aware signal weighting | ✅ | `confluence.py`에서 regime별 block_long/block_short (Step 11) |

---

## 구현 현황 요약 (2026-05-16)

| 카테고리 | ✅ | ⚠️ | ❌ | 📚 | 총계 |
|---|---|---|---|---|---|
| A. Binance API | 4 | 3 | 1 | 2 | 10 |
| B. 데이터 인프라 | 0 | 0 | 1 | 3 | 4 |
| C. 백테스트 프레임 | 0 | 0 | 0 | 11 | 11 |
| D. Perp/Funding | 0 | 2 | 0 | 5 | 7 |
| E. Microstructure | 0 | 1 | 8 | 1 | 10 |
| F. Momentum | 0 | 0 | 8 | 1 | 9 |
| G. Liquidation | 0 | 2 | 0 | 4 | 6 |
| H. Macro | 0 | 2 | 0 | 3 | 5 |
| I. 리스크 관리 | 5 | 1 | 0 | 0 | 6 |
| J. 시스템 설계 | 1 | 1 | 1 | 4 | 7 |
| K. TA 시그널 | 3 | 3 | 4 | 0 | 10 |
| L. 이벤트/뉴스 | 2 | 2 | 2 | 3 | 9 |
| M. 고급 주제 | 0 | 0 | 6 | 0 | 6 |
| **합계** | **15** | **17** | **31** | **37** | **100** |

**구현률:** ✅+⚠️ 합산 32/100 (참고만 제외 시 32/63 = 51%)

## 다음 작업 우선순위 (미구현 ❌ 중에서)

**즉시 (Phase 3 진행 중과 연계):**
- #71 Adaptive Strategies → Step 11 장세 판별
- #80 RSI Regime Filter → Step 11과 결합
- #81 ADX Trend Strength → Step 11
- #85 SuperTrend → Step 12 trailing stop
- #100 Regime-aware Weighting → Step 11 핵심

**고급 시그널 신규 (Step 13+):**
- #35~42 OFI/Order Book Asymmetry — 거래소 LOB 데이터 수집 필요
- #43~51 Intraday Momentum — 시간대 패턴
- #95 CVD — 체결 흐름

**리스크 강화:**
- #93 Stablecoin depeg — kill switch 트리거 추가
- #94 Exchange incident — kill switch 트리거 추가

**데이터 확장:**
- #13 CoinMarketCap → Step 5 BTC.D 수집
- #79 VWAP → intraday 보조 지표

---

## 사용 방법

이 파일은 **작업 인덱스이자 진행 체크리스트**입니다.
- 새 모듈 구현 시 관련 # 번호를 코드 docstring에 명시 (예: `# Ref: #35 OFI`)
- 구현 완료 후 이 파일의 상태를 ❌ → ⚠️ → ✅ 로 갱신
- 분기마다 1회 미구현 항목 우선순위 재검토
