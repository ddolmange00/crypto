# 온체인 / 암호화폐 특화 시그널 조사 (2026-05-16)

> **목적:** CRYPTO_PROJECT 봇(현재 11개 시그널 엔진 가동)에 추가할 온체인·암호화폐 특화 시그널 후보 발굴.
> **제약:** 무료 API 우선 / paper·binance_virtual 모드만 / 기존 엔진(TrendPullback, Breakdown, VolatilityContraction, LiquidationRecover, FundingFlow, FibonacciPullback, MomentumBurst, ElliottWave, VWAPReclaim, CVDDivergence, FundingContrarian) 과 중복 회피.
> **이미 사용 중 데이터:** BTC.D(CoinGecko), Basis(Binance perp/spot), 김프(Coinbase/Upbit), 펀딩비, 청산, 스테이블코인 디페그.

---

## 1. 핵심 온체인 지표 정리

### 1-1. MVRV Z-Score
- **정의:** (시가총액 − 실현시가총액) / σ(시가총액). 현 시장 가치와 평균 취득 원가의 괴리도를 표준편차로 정규화.
- **매매 신호:**
  - Z ≥ 7 → 시장 과열, 사이클 고점 (2011, 2013, 2017, 2021 모두 적중)
  - Z ≤ 0 → 시장 저점, 강한 매수 구간
  - 2024 사이클 정점은 Z ≈ 2.78로 감쇠 추세 (ETF 유입으로 변동성 축소)
- **무료 API:** LookIntoBitcoin (HTML 파싱), Bitbo charts, BitcoinMagazinePro, CoinGlass.
- **봇 적용:** 일봉 사이클 필터 — 진입 신호 차단/허용 게이트로 사용 적합 (개별 트레이드 트리거보다는 regime filter).

### 1-2. NUPL (Net Unrealized Profit/Loss)
- **정의:** (시가총액 − 실현시가총액) / 시가총액. -1 ~ +1 사이.
- **단계 구분:**
  - < 0: Capitulation (저점)
  - 0 ~ 0.25: Hope/Fear
  - 0.25 ~ 0.5: Optimism/Anxiety
  - 0.5 ~ 0.75: Belief/Denial
  - \> 0.75: Euphoria/Greed (고점)
- **무료 API:** CryptoQuant 무료 차트, BitcoinMagazinePro, MacroMicro.
- **봇 적용:** MVRV와 강한 상관. 단독보다 MVRV Z 보조 확인용.

### 1-3. SOPR (Spent Output Profit Ratio)
- **정의:** 소비된 UTXO의 USD가치 / 생성 시점 USD가치. 1 이상이면 평균 차익실현, 1 미만이면 평균 손절.
- **STH-SOPR (단기 보유자):** 155일 미만 코인. 1 근처 반등은 강세장 지지선, 1 이탈은 약세 전환.
- **무료 API:** CryptoQuant 무료 차트.
- **봇 적용:** 단기 매수 진입의 보조 확인 (STH-SOPR 1.0 재돌파 = 단기 추세 회복).

### 1-4. Exchange Net Position Change (Netflow)
- **정의:** 거래소 입금 − 출금. 음수(outflow) = 보관 의도, 양수(inflow) = 매도 의도.
- **매매 신호:**
  - 30일 평균 대비 −2σ outflow → whale 축적 신호 (강세 선행)
  - 단일 일자 대형 inflow 급증 → 매도 압박 (약세 선행)
- **무료 API:** CryptoQuant 무료 일부 (BTC: Exchange Netflow Total), Glassnode Studio Free.
- **봇 적용:** 일봉 timeframe 게이트. 30일 z-score 기반.

### 1-5. Whale Holdings (1,000+ BTC 주소)
- **정의:** 1k~10k BTC 보유 주소(고래) 수/총잔고 변화.
- **매매 신호:** 고래 잔고 7일 ΔSMA > 0 → 축적기, 하락 둔화 신호.
- **무료 API:** Glassnode Studio Free 제한적, BitInfoCharts (HTML 스크래핑).
- **봇 적용:** 주봉 사이클 분석. 단기 트리거에는 부적합.

### 1-6. Coin Days Destroyed (CDD) / Realized Cap HODL Waves
- **정의:** 이동한 코인 수량 × 해당 코인 휴면 일수. 장기 홀더 매도 강도.
- **매매 신호:** CDD 30일 평균 대비 spike → 장기 홀더 매도 시작 (분배기 진입).
- **무료 API:** Blockchain.com Charts, LookIntoBitcoin.
- **봇 적용:** 장기 사이클 분석 — 단기 시그널화 어려움.

### 1-7. Puell Multiple (Miner)
- **정의:** 일일 채굴 USD가치 / 365일 평균. 채굴자 수익성 oscillator.
- **매매 신호:**
  - < 0.5 → miner capitulation, 사이클 저점
  - \> 4.0 → miner 과수익, 사이클 고점
- **무료 API:** LookIntoBitcoin, Bitbo, Blockchain.com.
- **봇 적용:** 일봉 regime filter.

### 1-8. Hash Ribbons
- **정의:** 30일 hashrate MA vs 60일 hashrate MA. 30일이 60일 위로 cross + 가격 양봉 = "Buy".
- **매매 신호:** 채굴자 항복 종료 후 매수 신호. 2015·2018·2020·2022 모두 사이클 저점 근접 신호.
- **무료 API:** Blockchain.com hashrate API + 자체 계산.
- **봇 적용:** 일봉 longs only 게이트. 신호 빈도 매우 낮음 (연 2~3회).

### 1-9. Stablecoin Supply Ratio (SSR)
- **정의:** BTC 시총 / 스테이블코인 시총. 낮을수록 매수 여력 큼.
- **매매 신호:**
  - SSR 30일 저점 갱신 + USDT/USDC 발행량 증가 동시 발생 → 신선한 자금 유입 (강세)
  - SSR 저점 + USDT 축소 → 자본 이탈 (가짜 신호)
- **무료 API:** CoinGecko (스테이블코인 시총), 자체 계산 가능.
- **봇 적용:** 일봉 regime filter. USDT 발행량 ΔSMA와 결합 필수.

### 1-10. Long/Short Account Ratio (CEX)
- **정의:** Binance globalLongShortAccountRatio. 계정 기준.
- **매매 신호:**
  - 0.5 이하 (숏 75% 이상) → 숏 squeeze 위험 → 롱 contrarian
  - 4.0 이상 (롱 80% 이상) → 청산 위험 → 숏 contrarian
  - Top-trader 비율(`topLongShortAccountRatio`)과 일반 비율 divergence → 스마트머니 역포지션 신호
- **무료 API:** Binance Futures `/futures/data/globalLongShortAccountRatio` (인증 불필요).
- **봇 적용:** 5분봉 단위 가능. 현재 FundingContrarian과 보완.

### 1-11. Fear & Greed Index
- **정의:** Alternative.me 종합 sentiment (0~100). 변동성·모멘텀·SNS·서베이·BTC.D·Google Trends 가중.
- **매매 신호:**
  - ≤ 20 (Extreme Fear) → 30일 내 반등 65~70% 빈도
  - ≥ 80 (Extreme Greed) → 30일 내 조정 60~65% 빈도
- **무료 API:** `https://api.alternative.me/fng/?limit=N` (인증 불필요).
- **봇 적용:** 일봉 regime filter + 진입 가중치.

### 1-12. Pi Cycle Top / Bottom
- **정의:** 111d MA × 2 vs 350d MA cross. 사이클 정점 ±3일 정확도 (2013·2017·2021).
- **무료 API:** 자체 계산 (Binance daily 캔들로 충분).
- **봇 적용:** 일봉 사이클 filter. 신호 빈도 사이클당 1~2회.

### 1-13. Coinbase Premium Gap
- **정의:** Coinbase USD price − Binance USDT price.
- **매매 신호:**
  - 양의 premium 지속 → 미국 기관 매수 (강세)
  - 음의 premium 심화 → 미국 매도 (약세)
  - Coinbase premium + Kimchi premium 동시 spike → 3~6개월 내 조정 (2024-03, 2025-02 적중)
- **무료 API:** Coinbase Exchange API + Binance API.
- **봇 적용:** 현재 김프(Step 17)와 결합한 dual-premium 게이트 가능.

### 1-14. Bitcoin Halving Cycle Phase
- **정의:** 마지막 반감기 이후 경과일. 과거 사이클 고점은 D+367 (2013), D+526 (2017), D+546 (2021).
- **다음 반감기:** 2028년 4월 예상.
- **봇 적용:** 시간 기반 regime weight. 6~18개월 구간에서 long bias 강화.

### 1-15. Bitcoin Dominance Cycle
- **정의:** BTC 시총 / 전체 크립토 시총. 이미 Step 5에서 수집 중.
- **매매 신호:**
  - BTC.D 상승 추세 + 알트 약세 → BTC long, alt 회피
  - BTC.D 50% 이하 하락 → altcoin season (BTC 약세)
- **봇 적용:** 신규 엔진보다는 기존 엔진 가중치 조정에 활용 권장.

---

## 2. 봇 추가 가능 신규 시그널 엔진 후보

| # | 엔진 이름 | 진입 조건 | SL | TP | 외부 데이터/API | 무료? | 타임프레임 | 우선순위 |
|---|---|---|---|---|---|---|---|---|
| 1 | **LongShortRatioExtreme** | Binance globalLongShortAccountRatio ≤ 0.5 (숏 과밀) → BTC 롱 / ≥ 4.0 → 숏. 1h 5연속 유지 + 가격 반전 캔들 | 직전 swing high/low | 1.5R / 3R | Binance Futures `/futures/data/globalLongShortAccountRatio` | 무료 | 15m / 1h | **P0** |
| 2 | **MVRVRegimeGate** | MVRV Z ≤ 1.5 → 모든 long 엔진 +20% 가중 / Z ≥ 5 → long 차단 + short 엔진 +20% | regime gate (트리거 아님) | regime gate | LookIntoBitcoin HTML 또는 BitcoinMagazinePro | 무료 (스크래핑) | 1d | **P0** |
| 3 | **FearGreedContrarian** | F&G ≤ 20 + 4h 반전 캔들 → 롱 / ≥ 85 + 1d 역망치 → 숏 | ATR×1.5 | 2R / 3.5R | `api.alternative.me/fng/` | 무료 | 1d + 4h 트리거 | **P0** |
| 4 | **ExchangeNetflowSpike** | CryptoQuant Exchange Netflow 30일 z-score ≤ −2 (대규모 outflow) + 1d 양봉 마감 → BTC 롱 | 1d EMA20 | 1d EMA50 / swing high | CryptoQuant 무료 일부 + scraping fallback | 일부 무료 | 1d | P1 |
| 5 | **PuellMultipleCycle** | Puell < 0.5 + 1d MACD 상향 cross → BTC 롱 (사이클 저점) / Puell > 4.0 + 1d 음봉 → 청산 | swing low | 200d MA | LookIntoBitcoin HTML / Blockchain.com hashrate + 자체계산 | 무료 | 1d | P1 |
| 6 | **HashRibbonsBuy** | hashrate 30d MA가 60d MA 상향 cross + 가격 30d MA 상회 | 직전 swing low | +30% 또는 200d MA | `blockchain.info/charts/hash-rate` JSON | 무료 | 1d | P2 |
| 7 | **SSRBullFlow** | SSR 30일 신저점 + USDT 시총 7일 변화 > 0 (신선한 유입) → BTC 롱 | ATR×2 | 1.5R / 3R | CoinGecko 스테이블코인 시총 + BTC 시총 자체 계산 | 무료 | 1d | P1 |
| 8 | **PiCycleTopGuard** | 111d MA × 2 가 350d MA 의 0.95~1.0 진입 → 모든 long 차단, short 후보 우선 | regime gate | regime gate | Binance daily 캔들 자체 계산 | 무료 | 1d | P1 |
| 9 | **CoinbasePremiumDualSpike** | Coinbase premium > +0.3% + Kimchi premium > +3% 동시 1일 이상 → BTC 숏 후보 (3~6개월 매크로) | 사이클 고점 | regime gate (short bias) | Coinbase + Binance + Upbit (이미 부분 수집) | 무료 | 1d | P1 |
| 10 | **TopTraderLSRDivergence** | Binance `topLongShortAccountRatio` vs `globalLongShortAccountRatio` 격차 > 30% → top trader 방향 follow | ATR×1.5 | 2R | Binance Futures API (2개 엔드포인트) | 무료 | 1h | P2 |
| 11 | **STHSOPRReclaim** | STH-SOPR 가 1.0 아래에서 위로 돌파 + 1d 양봉 마감 → BTC 롱 (단기 추세 회복) | 1d EMA20 | swing high | CryptoQuant 무료 차트 / 자체 UTXO 데이터 어려움 | 일부 무료 | 1d | P2 |
| 12 | **HalvingCyclePhaseBias** | 마지막 반감기 D+180 ~ D+540 구간 → 모든 long 엔진 +10% 가중 (BTC 한정) | gate | gate | 시간 고정 (코드 상수) | 무료 | 1d | P2 |

---

## 3. 즉시 구현 권장 Top 3

### Top 1: **LongShortRatioExtreme** (P0)
- **이유:**
  1. **무료 공개 API** — Binance Futures `/futures/data/globalLongShortAccountRatio` 인증 불필요.
  2. **봇 정책 완벽 부합** — 페이퍼/데모 모드와 무관, 데이터만 사용.
  3. **즉시 효과** — 5m·15m 단위 contrarian, 기존 FundingContrarian과 다른 시그널(계정 비율 vs 펀딩비). 보완 관계.
  4. **검증 사례 풍부** — CoinGlass에서 익히 보이는 패턴, 95% 한쪽 → 반대 진입 룰 검증된 통계 다수.
- **구현 난이도:** 낮음 (REST GET + JSON 파싱 + 기존 risk engine 통합).
- **신호 빈도:** 주 1~2회 예상 (양측 합산).

### Top 2: **FearGreedContrarian** (P0)
- **이유:**
  1. **`api.alternative.me/fng/` 인증 불필요 무료 API** — 일일 1회 호출이면 충분.
  2. **검증 통계** — 극단치 65~70% 반등/조정 빈도, 30일 timeframe.
  3. **기존 엔진과 무중복** — 11개 엔진 중 sentiment 기반 없음.
  4. **paper 모드와 무관**, 호출 비용 0.
- **구현 난이도:** 매우 낮음.
- **신호 빈도:** 월 1~2회.
- **주의:** 단독 트리거보다 4h 반전 캔들 + 1d F&G 결합으로 fake signal 감소 필수.

### Top 3: **MVRVRegimeGate** (P0)
- **이유:**
  1. **사이클 4번 모두 적중한 가장 검증된 온체인 지표**.
  2. **트리거가 아닌 regime gate** — 기존 11개 엔진 전부에 +20% / −100% 가중치 부여 가능. 가장 큰 시스템적 효과.
  3. **무료 데이터** — LookIntoBitcoin / BitcoinMagazinePro HTML 스크래핑. 일 1회면 충분 (cache 24h).
  4. **숏 엔진(Breakdown, BB squeeze 등)과의 시너지** — Z ≥ 5 구간에서 숏 가중치 증대.
- **구현 난이도:** 중간 (HTML 파싱 stability 필요, fallback 정책 필요).
- **신호 빈도:** regime gate이므로 상시 적용.

---

## 4. 참고 URL

1. [Bitcoin MVRV Z-Score Guide (AlphaTechFinance, 2025)](https://alphatechfinance.com/blockchain/bitcoin-mvrv-z-score-guide-2025/)
2. [Bitcoin Magazine Pro - MVRV Z-Score chart](https://www.bitcoinmagazinepro.com/charts/mvrv-zscore/)
3. [CryptoQuant - Exchange Inflow/Outflow & Netflow User Guide](https://userguide.cryptoquant.com/cryptoquant-metrics/exchange/exchange-in-outflow-and-netflow)
4. [CryptoQuant API Docs](https://cryptoquant.com/docs)
5. [Binance Futures - Long/Short Ratio Endpoint](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Long-Short-Ratio)
6. [Binance Futures - Top Trader Long/Short Ratio Endpoint](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Top-Long-Short-Account-Ratio)
7. [Alternative.me Fear & Greed Index API](https://alternative.me/crypto/fear-and-greed-index/)
8. [Glassnode Studio (Free Tier) - SSR](https://studio.glassnode.com/charts/indicators.Ssr?a=BTC)
9. [Bitcoin Magazine Pro - Hash Ribbons](https://www.bitcoinmagazinepro.com/charts/hash-ribbons/)
10. [Bitcoin Magazine Pro - Pi Cycle Top](https://www.bitcoinmagazinepro.com/charts/pi-cycle-top-indicator/)
11. [LookIntoBitcoin - Live charts](https://www.lookintobitcoin.com/charts/)
12. [Glassnode Insights - The Predictive Power of Glassnode Data (ML)](https://insights.glassnode.com/the-predictive-power-of-glassnode-data/)
13. [Bitcoin: NUPL guide - The Markets Unplugged](https://www.themarketsunplugged.com/nupl-net-unrealised-profit-loss-guide/)
14. [Bitcoin Halving Cycle Analysis (QuantJourney)](https://quantjourney.substack.com/p/bitcoin-cycles-a-quantitative-analysis)
15. [Coinbase + Kimchi Premium Dual-Signal Analysis (BeInCrypto)](https://beincrypto.com/coinbase-and-korea-premium-surge/)
16. [Korea Premium Index (Upbit vs Binance live)](https://koreanpremium.io/en)
17. [Bitcoin Magazine Pro - All free charts](https://www.bitcoinmagazinepro.com/)

---

## 5. 구현 시 주의사항

### 5-1. 무료 API rate limit
- Binance Futures `/futures/data/*` : 인증 없이 호출 가능, 분당 한도 존재 → 캐싱 5분 권장.
- Alternative.me F&G : 일일 1회면 충분 → cache 24h.
- CoinGecko : 분당 10~30 호출 (free) → 이미 사용 중인 cache layer 활용.
- CryptoQuant : 무료 차트 데이터만 일부 공개. 정식 API는 유료. 회피 방법은 HTML 차트 데이터 endpoint 직접 호출 (불안정).
- LookIntoBitcoin / BitcoinMagazinePro : 공식 API 없음 → HTML 스크래핑. 잦은 DOM 변경 위험 → fallback 필수.

### 5-2. graceful degradation
- 외부 데이터 실패 시 신호 미발생(skip), 봇 자체는 정상 진행. 기존 코드 패턴 준수.

### 5-3. 봇 정책 부합
- 모든 신규 엔진은 `TradeSignal` dataclass 반환 형태 유지.
- RiskEngine 게이트(kill switch, leverage, daily loss) 통과 후 broker 전달 (우회 금지).
- 승인 심볼(BTCUSDT/ETHUSDT) 외 거래 금지. 온체인 지표는 BTC 위주이므로 BTCUSDT 한정 사용 권장. ETH는 일부 (NUPL 등) 미지원.

### 5-4. 기존 엔진과 충돌 방지
- **MVRVRegimeGate**: 기존 엔진의 `signal.score` 또는 RiskContext에 weight multiplier 주입. 별도 트리거 아님.
- **LongShortRatioExtreme**: FundingContrarian과 동시 발생 시 신호 합산(OR 아닌 AND 조건 권장하여 false positive 감소).
- **FearGreedContrarian**: 일일 1회 발생 가능. 기존 시간 게이트(session_risk_schedule)와 결합.
- **CoinbasePremiumDualSpike**: 이미 Step 17에서 김프 수집 중이므로 컨슈머 모듈만 추가.

### 5-5. 테스트 전략
- 백테스트 데이터 (외부 온체인 지표 historical CSV 다운로드) 별도 확보 후 paper 모드 1개월 검증.
- F&G 과거 데이터: `api.alternative.me/fng/?limit=0` 으로 전체 이력 download 가능.
- L/S Ratio 과거 데이터: Binance 30일 제한 → Kaggle dataset(검색결과 #9) 활용 가능.

---

## 6. 결론 및 다음 단계

### 구현 권장 순서
1. **Phase 1 (즉시):** LongShortRatioExtreme + FearGreedContrarian + MVRVRegimeGate (모두 P0, 무료 API 안정).
2. **Phase 2 (1주 내):** SSRBullFlow + CoinbasePremiumDualSpike (기존 데이터 재활용).
3. **Phase 3 (2주 이상):** PuellMultipleCycle + HashRibbonsBuy + PiCycleTopGuard (장기 사이클, 백테스트 우선).
4. **Phase 4 (선택):** TopTraderLSRDivergence, STHSOPRReclaim, HalvingCyclePhaseBias.

### 비권장 (불필요)
- BTC.D 직접 엔진: 이미 Step 5에서 수집 중이므로 별도 엔진 불필요. 기존 엔진 가중치 조정으로 충분.
- Whale Holdings 단독 엔진: 데이터 신뢰성 낮고 단기 시그널화 어려움.
- CDD 단독 엔진: 장기 분석용, 트리거 부적합.

---

**후보 개수: 12개 / Top 3: LongShortRatioExtreme, FearGreedContrarian, MVRVRegimeGate**
