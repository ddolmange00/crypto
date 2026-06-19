# 코인 유명 트레이더 매매법 조사 (2026-05-16)

> 본 문서는 CRYPTO_PROJECT 봇에 추가할 신규 시그널 엔진 후보 발굴을 위한 조사 보고서입니다.
> 기존 11개 엔진(TrendPullback, Breakdown, VolatilityContraction, LiquidationRecover, FundingFlow,
> FibonacciPullback, MomentumBurst, ElliottWave, VWAPReclaim, CVDDivergence, FundingContrarian)과
> **중복되지 않는** 신규 후보만 정리합니다.

---

## 1. 트레이더별 핵심 매매법

### 1-1. Crypto Cobain (@CryptoCobain) — 추세 + 펀딩 + 청산

CTO 출신, BitMEX 시절부터 활동한 트레이더. 펀딩비와 청산 데이터를 활용하는 컨트래리언 + 모멘텀 혼합형.

- **룰 1: 펀딩비 극단값 컨트래리언**
  - 펀딩 +0.05% 이상 지속(8h 기준) + OI 신고가 → 단기 숏 (3~5%)
  - 펀딩 -0.03% 이하 + 가격이 1d EMA 위 → 롱 스윕 매수
- **룰 2: 청산 캐스케이드 후 반전**
  - 1시간 내 대규모 청산($50M+) 발생 후 첫 회복 캔들(volume spike)에서 반대 방향 진입
  - SL: 청산 wick 외부 0.2~0.5%
- **룰 3: OI 신고가 + 가격 신고가 미달성 (bearish divergence)** → 숏 신호
- 출처: 펀딩비/청산 관련 일반 트레이딩 룰 인용 (Coinbase, Phemex, Gate)

### 1-2. Hsaka (@HsakaTrades) — 데이트레이딩

- **룰 1: 스윕 + 리클레임 (SFP 변형)**
  - 직전 swing high/low 일시 돌파(wick) 후 같은 캔들 또는 다음 캔들이 range 내부에서 마감
  - 4h 차트가 가장 신뢰 — 진입은 1h/15m 트리거
- **룰 2: HTF → LTF 톱다운**
  - 큰 시간프레임(4h+) 방향 먼저 확정 → 작은 시간프레임은 트리거 용도로만
- **룰 3: 최근 가격 액션에 더 큰 가중치** — 1주일 전 레벨보다 최근 24h 레벨 우선
- **룰 4: Demand/Supply Zone 진입** — 강한 임펄스 캔들이 시작된 base 영역으로 재방문 시 진입
- 출처: Scribd "Trading Tips From Hsaka" 공개 PDF

### 1-3. Pentoshi (@Pentosh1) — 매크로 + 차트

- **룰 1: 스케일 인(Scale-In)**
  - 목표 진입가를 미리 분할 (예: 4단계 ladder)
  - 시장이 자기에게 오게 두고 추격 매수 금지
- **룰 2: 매크로 다운트렌드에서는 spot only, no leverage** — 청산 리스크 차단
- **룰 3: 펀더멘털 + 차트 confluence** — 언락/언스테이킹 큐 등 supply overhang 체크
- 출처: CoinDesk 2025-10 인터뷰

### 1-4. CryptoKaleo (@CryptoKaleo) — 차트 분석

- **룰 1: 클래식 차트 패턴 (Inverse H&S 84%, H&S 82%, Double Bottom 82% success rate 기준)**
  - 네크라인 brake + retest 후 진입
- **룰 2: 알트코인은 BTC가 안정될 때만 매매** — BTC 변동성 ↑ 구간은 알트 관망
- 출처: TradingView CryptoKaleo 프로필 + altfins 패턴 가이드

### 1-5. DonAlt (@CryptoDonAlt) — 스윙 트레이딩

가장 코드화하기 쉬운 룰을 보유한 트레이더.

- **룰 1: HTF SFP (Swing Failure Pattern)** — 일봉/주봉에서만 진입
  - 직전 swing 돌파 후 같은 일봉이 range 내부 마감 시 다음 봉에서 진입
  - SL: 0.2~0.5% beyond wick
  - TP: 직전 반대 swing
- **룰 2: 수평 S/R only, 추세선 무시** — 기관이 추세선 안 보기 때문
- **룰 3: 인디케이터 무시, "blood/euphoria" 만 본다** — 패닉 매수 / 유포리아 매도
- **룰 4: 주봉/월봉 신호 대기** — 빈번 매매 금지
- 출처: Bitget "DonAlt Strategy Guide" 2026, IQ.wiki

### 1-6. Cobie (@cobie) — 매크로 사이클 + 알트 전환

- **룰 1: 사이클 후반 BTC → ETH → 대형 알트 → 소형 알트 로테이션**
  - BTC.D 하락 + ETH/BTC 상승 시 알트 비중 증가
- **룰 2: Long the Long Trade** — 메가 트렌드(사이클) 잡으면 끝까지 보유
- 출처: Token Dispatch "Cobie: The Long Trade"

### 1-7. GCR (@GiganticRebirth) — 거시 + 컨트래리언

- **룰 1: 역추세(Reverse Trade) 마스터** — 시장 컨센서스 반대 베팅
  - 단, 펀더멘털 결함 확실할 때만 (LUNA 숏 사례)
- **룰 2: 알트는 사이클 반전 초입에서 리스크 ↑, 강세 후반은 리스크 ↓** — 일반 통념과 반대
- **룰 3: 거시 이벤트(대선/정책) 베팅** — 정치 폴리마켓 + 알트 베타
- 출처: ARKM Research, Phemex Academy

### 1-8. Benjamin Cowen — 데이터 기반

- **룰 1: Risk Metric 기반 동적 DCA**
  - Risk Score 0~1 (가격, 20W SMA, fair value, 시간 변수 합성)
  - Risk < 0.3: aggressive buy, Risk > 0.7: scale out, Risk > 0.85: aggressive sell
- **룰 2: 로그회귀밴드(Logarithmic Regression Bands)** — fair value 이탈 시 매매
- 출처: Into the Cryptoverse, TradingView "Benjamin Cowen's Simplified Risk Metric"

### 1-9. Murad Mahmudov (@MustStopMurad) — 알트/밈 사이클

- **룰 1: Cult Coin 필터**
  - 6개월 이상 생존
  - 온체인 유기적 홀더 증가 (concentrated whale 제외)
  - 75% 드로다운 견디는 커뮤니티
- **룰 2: 하이퍼-갬블링 vs 컬트** 분리 — 신규 밈 단기 트레이딩, 컬트는 장기 보유
- 출처: Token2049 발표, Cointelegraph, Bitcoin Magazine

### 1-10. Inversebrah (@inversebrah) — 컨트래리언

- **룰 1: Fear & Greed Index 컨트래리언**
  - F&G ≤ 20 (Extreme Fear): aggressive buy
  - F&G ≥ 80 (Extreme Greed): aggressive sell
  - 1145% return vs buy-and-hold 백테스트 사례
- **룰 2: 크립토 트위터(CT) 유포리아 정량화** — 유명 인플루언서 동시 불리시 → 단기 숏
- 출처: AInvest 컨트래리언 플레이북, Zignaly F&G 가이드

### 1-11. Jason Pizzino — 사이클 분석 (유튜브)

- **룰 1: Wyckoff 사이클 + 12주 MA 횡단**
- **룰 2: 분기별 사이클 timing** — 거시 + 차트 confluence
- 출처: YouTube 채널 (검색 한계로 일반 사이클 분석 참조)

---

## 2. 봇 추가 가능 신규 시그널 엔진 후보 (구조화)

> 기존 11개 엔진과 중복되지 않는 후보만 정리.
> 우선순위: P0 = 즉시 구현, P1 = 차주 구현, P2 = 검토 후 결정

| # | 엔진 이름 | 진입 조건 | SL | TP1 | TP2 | 외부 데이터 | 우선순위 |
|---|---|---|---|---|---|---|---|
| 1 | **HTFSwingFailure** (DonAlt SFP) | 1d/4h swing high(low) wick 돌파 + 같은 봉 또는 다음 봉 range 내부 마감 | wick 외부 0.3% | 직전 반대 swing 50% | 직전 반대 swing 100% | 캔들만 | **P0** |
| 2 | **FearGreedContrarian** (Inversebrah) | F&G ≤ 20 → 롱 / ≥ 80 → 숏 + 일봉 반전캔들 confirm | 진입가 -5% (롱) | +5% | +10% | alternative.me F&G API | **P0** |
| 3 | **BTCDominanceAltRotation** | BTC.D 50일선 하향 break + BTC 가격 횡보(ATR 축소) + 알트 ETH/BTC 상승 → 알트 롱 | -3% | +5% | +10% | TradingView BTC.D | **P0** |
| 4 | **OIPriceDivergence** | 가격 신고가 but OI 미달성 → 숏 / 가격 신저점 but OI 감소 → 롱 | swing 외부 | 1.5R | 3R | Binance Futures OI | **P1** |
| 5 | **StablecoinInflowSurge** | USDT/USDC 거래소 inflow 24h 합계 $200M↑ + BTC funding 중립 → 롱 (48~72h 선행) | -3% | +5% | +10% | CryptoQuant / Glassnode | **P1** |
| 6 | **ExchangeOutflowAccum** | BTC/ETH 거래소 잔고 30일 추세 하락 + 가격 -10~20% 조정 → 분할 롱 | -7% | +10% | +20% | Glassnode / CryptoQuant | **P1** |
| 7 | **DemandZoneRevisit** (Hsaka) | 강한 임펄스 캔들(volume 2σ↑)의 base 영역으로 재방문 + 반전캔들 | base 외부 | 1.5R | 3R | 캔들 + volume | **P1** |
| 8 | **RiskMetricDCA** (Cowen) | risk_score = z(price, 20W SMA, log regression) ∈ [0,1]. <0.3 → 점진 매수, >0.75 → 점진 매도 | n/a (DCA) | n/a | n/a | 자체 계산 | **P2** |
| 9 | **OIATHFundingExtreme** | OI 신고가 + funding ≥ +0.05% 8h 지속 → 숏 reversal | OI ATH 가격대 +2% | -3% | -6% | OI + funding | **P1** |
| 10 | **InfluencerEuphoria** | CT(NewsAPI/CryptoPanic) "ATH/moon/parabolic" 키워드 24h count 90% percentile 초과 → 숏 | +5% | -3% | -7% | NewsAPI + 사회 모니터 | **P2** |
| 11 | **ScaleInLadder** (Pentoshi) | 매크로 다운트렌드 확인 시 4단계 -2%/-4%/-6%/-8% 지정가 ladder | -10% | +5% | +10% | 매크로 컨텍스트 | **P2** |
| 12 | **MultiTFConfluence** (Hsaka) | 4h 추세 방향 + 1h pullback + 15m 반전캔들 3중 정합 | 15m swing | 1.5R | 3R | 캔들만 | **P1** |

---

## 3. 즉시 구현 권장 Top 3

### Top 1: **HTFSwingFailure** (P0)
- **사유**: DonAlt가 공개적으로 65% 승률을 주장하는 룰. 일봉/주봉 신호만 사용하므로 시그널 수 적고 노이즈 낮음. 현재 봇의 11개 엔진은 대부분 LTF(15m~1h) 중심이라 HTF 보강 효과 큼. 외부 데이터 의존 없이 캔들만으로 구현 가능.
- **구현 난이도**: 낮음 (3~5일)
- **추가 데이터**: 없음 (기존 candles_1d / candles_4h 활용)

### Top 2: **FearGreedContrarian** (P0)
- **사유**: alternative.me에서 무료 공개 API 제공, 일봉 기반이라 호출 비용 미미. 컨트래리언 진입은 봇의 약점인 "추세 추종 일색"을 보완. 백테스트 1145% return 근거 존재.
- **구현 난이도**: 매우 낮음 (1~2일)
- **추가 데이터**: `https://api.alternative.me/fng/?limit=30` (무료, 키 불필요)

### Top 3: **BTCDominanceAltRotation** (P0)
- **사유**: 봇의 승인 심볼 확장 시(BTC/ETH 외 알트 추가) 필수 게이트. 알트 진입 타이밍을 거시 신호로 컷오프 가능. 현재 봇에는 거시-알트 연결 로직 부재.
- **구현 난이도**: 중간 (5~7일, BTC.D 데이터 소스 확보 + ETH/BTC ratio 계산)
- **추가 데이터**: TradingView 스크래핑 또는 CoinGecko `global` 엔드포인트

---

## 4. 참고 URL

1. [Crypto Funding Rates: How to Trade Them — Altrady](https://www.altrady.com/blog/crypto-trading-strategies/crypto-funding-rates-explained)
2. [Trading Tips From Hsaka — Scribd PDF](https://www.scribd.com/document/643002988/Trading-tips-from-Hsaka)
3. [DonAlt Strategy Guide — Bitget Academy](https://www.bitget.com/academy/donalt-and-crypto-trading-in-2026-a-comprehensive-guide-for-american-beginners)
4. [Cobie: The Long Trade — Token Dispatch](https://www.thetokendispatch.com/p/cobie-the-long-trade)
5. [GCR Crypto: From $1K to $1B — Phemex Academy](https://phemex.com/academy/who-is-gcr-crypto-anonymous-trader-journey)
6. [Benjamin Cowen Risk Metric — TradingView Script](https://www.tradingview.com/script/H4iCbDci-Benjamin-Cowen-s-Simplified-Risk-Metric/)
7. [Murad's Memecoin Supercycle Thesis — Bitcoin Magazine](https://bitcoinmagazine.com/culture/murads-memecoin-supercycle-bitcoin-aligned)
8. [Pentoshi HYPE Position Analysis — CoinDesk](https://www.coindesk.com/markets/2025/10/18/analyst-says-he-nibbled-hype-below-usd34-eyes-usd28-area-as-downtrend-persists)
9. [Swing Failure Pattern Strategy — QuantVPS](https://www.quantvps.com/blog/swing-failure-pattern-strategy)
10. [BTC Dominance Zones for Altseason — TradingView Indicator](https://www.tradingview.com/script/TFK1ZiOg-BTC-Dominance-Zones-For-Altseason/)
11. [Whale Watching: On-Chain Signals for Crypto Traders — Blofin](https://blofin.com/en/academy/education/whale-watching-on-chain)
12. [Fear and Greed Contrarian Playbook — AInvest](https://www.ainvest.com/news/seizing-undervalued-crypto-opportunities-extreme-market-fear-contrarian-playbook-bitcoin-fear-greed-index-2512/)
13. [Open Interest Divergence Strategy — Gate.com Wiki](https://www.gate.com/crypto-wiki/article/how-do-crypto-derivatives-market-signals-predict-price-movements-futures-open-interest-funding-rates-liquidation-data-long-short-ratio-and-options-explained-20260129)
14. [Altseason Index Guide — KuCoin](https://www.kucoin.com/learn/crypto/what-is-altcoin-season-and-how-to-trade-altcoins)
15. [Hsaka Twitter/X Profile](https://twitter.com/hsakatrades)
16. [Murad Mahmudov Twitter/X Profile](https://x.com/muststopmurad)

---

## 5. 추가 권장 사항 (주인님 검토 요청)

1. **F&G API 무료 호출** — 키 불필요, 일 1회 호출로 충분. `engine/observe/scanner/`에 `fear_greed_client.py` 신규 모듈 권장.
2. **BTC.D 데이터 소스** — CoinGecko `global` 엔드포인트(`/api/v3/global`) 활용 권장. `market_cap_percentage.btc` 필드.
3. **OI 데이터** — Binance Futures `/fapi/v1/openInterest` 기본 호출 가능. `binance_live_client.py` 확장 권장.
4. **Stablecoin 인플로우** — CryptoQuant 유료. 대안: Binance USDT 잔고 변화 polling (불완전하지만 무료).
5. **메타 결정** — 11개 → 23개로 늘어나는 경우, 동시 시그널 충돌 처리 룰(우선순위 / weighted vote) 추가 설계 필요.
