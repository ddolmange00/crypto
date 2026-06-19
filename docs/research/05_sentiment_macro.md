# Sentiment / Macro / Options 시그널 조사 (2026-05-16)

> CRYPTO_PROJECT 신규 시그널 엔진 발굴 — 분야: Sentiment / Macro / Options 결합 전략
> 기존 11개 엔진(TrendPullback, Breakdown, VolatilityContraction, LiquidationRecover,
> FundingFlow, FibonacciPullback, MomentumBurst, ElliottWave, VWAPReclaim,
> CVDDivergence, FundingContrarian)과 중복 회피.

---

## 0. 조사 범위 및 원칙

- 무료/공개 API 우선 (Alternative.me, yfinance, FRED, Deribit public, Google Trends, CoinGecko)
- paper / binance_virtual 모드 운영 정책 부합 — 실거래 발주 코드 추가 X
- Sentiment 단독 진입은 노이즈가 크므로 **기존 시그널 + sentiment 가산/필터** 활용 우선
- 기존 us_market_client (yfinance), event_calendar_client (FRED), social_monitor_client
  (NewsAPI/CryptoPanic) 인프라 재사용

---

## 1. 핵심 지표별 매매 룰

### 1-1. Crypto Fear & Greed Index (Alternative.me)

- **API**: `https://api.alternative.me/fng/?limit=N&format=json` (무료, 키 불필요, CORS 허용, 5분 캐시)
- **구성 요소**: 변동성(25%) + 모멘텀/거래량(25%) + 소셜(15%) + 도미넌스(10%) + 트렌드(10%)
- **매매 신호**:
  - ≤ 20 (Extreme Fear) → 1d 캔들 반전 확인 후 **롱 가산** (역사적 바닥 신호)
  - ≥ 80 (Extreme Greed) → **숏 가산** 또는 신규 롱 진입 보수화
  - 25↔75 정상 범위 → 가중치 영향 없음
- **백테스트 근거**: 2018~2025 F&G ≤25 진입 전략이 +1,145% (단순 보유 +1,046% 대비 우위).
- **주의**: 단독 진입 위험. "극단값이 수 개월 지속" 사례 빈번 → 반드시 가격 액션 confirm 필요.

### 1-2. DXY ↔ BTC 역상관 (yfinance)

- **데이터**: 이미 `us_market_client.py`에서 DXY 수집 중
- **매매 신호**:
  - DXY 일봉 5일 -1% 이상 하락 + BTC 1h EMA50 위 → **롱 가산**
  - DXY 일봉 5일 +1% 이상 상승 + BTC 4h LH 형성 → **숏 가산**
- **주의 (2026 변화)**: JPMorgan 2026.3 리포트 — ETF 채택 후 BTC-DXY 상관이 일시 양전환.
  → 30일 rolling correlation을 함께 측정하여 |corr| ≥ 0.4일 때만 가산 적용.

### 1-3. VIX Spike (yfinance)

- **데이터**: us_market_client에서 VIX 수집 중
- **매매 신호 (역방향 = 컨트래리언)**:
  - VIX ≥ 30 + 다음 봉 VIX 하락 전환 → 위험자산 매수 시작 신호 → **롱 가산**
  - VIX ≥ 50 → 극단 공포, 1d 단위 BTC 바닥 형성 확률 ↑ (2025.4 BTC $75k 바닥 사례)
  - VIX < 15 (낮은 변동성) + BB 스퀴즈 → 변동성 폭발 임박 (방향 중립)
- **봇 활용**: 진입 가산 + 리스크 사이즈 조절 (VIX ≥ 30일 때 포지션 크기 50% 축소)

### 1-4. FOMC / CPI / NFP 이벤트 윈도우 (FRED + event_calendar_client)

- **현황**: event_calendar_client에 FOMC/CPI 일정 수집 인프라 존재
- **매매 신호 (필터 위주)**:
  - FOMC 발표 2h 전 ~ 30분 후 → **신규 진입 전면 차단** (변동성 +50~100%, 8/9 케이스 직후 평균 -11%)
  - CPI 발표 직후 5분 → **알고 프론트런 회피** (첫 5분 진입 금지)
  - CPI 발표 후 10~30분 윈도우 → 1차 매물 소화 후 방향성 진입 허용
- **봇 정책**: 안전망 우선. 알파 추구 X.

### 1-5. Deribit DVOL (BTC 30일 IV 지수)

- **API**: Deribit public REST `/public/get_volatility_index_data` (인증 불필요)
- **해석**: DVOL/20 = 일일 예상 변동폭 % (예: DVOL=80 → ±4%)
- **매매 신호**:
  - DVOL 24h Δ ≥ +30% → 변동성 폭발 임박 → **신규 진입 보수, 트레일링 SL 강화**
  - DVOL < 40 (장기 저변동성) + 가격 횡보 → 1d 안에 방향성 분출 임박 (VolatilityContraction과 결합)
  - DVOL z-score > +2 + VIX > 25 → 매크로 + 크립토 vol 동시 spike → **모든 신규 진입 차단**

### 1-6. BTC Options Max Pain (Deribit / Coinglass)

- **API**: Deribit `/public/get_book_summary_by_currency` 로 OI 집계 후 자체 계산 가능
- **메커니즘**: 만기 ±24h 윈도우에서 마켓메이커 헷지가 max pain 가격으로 핀.
- **매매 신호**:
  - 만기일 (월말 금요일 08:00 UTC) ±24h: spot이 max pain 대비 ±2% 이상 괴리
    → max pain 방향 **평균회귀 매매** (롱/숏 둘 다)
  - SL: swing high/low 너머
  - TP: max pain 가격 도달
- **주의**: 월말 만기 OI가 weekly보다 10배 이상 → monthly expiry에 한정 적용

### 1-7. 25 Delta Put-Call Skew (Deribit)

- **데이터**: Deribit option chain에서 ±25Δ put/call IV 차이
- **매매 신호**:
  - 25Δ Skew > +10% (puts 비싸짐, 공포) + 가격 swing low 형성 → **롱 가산 (컨트래리언)**
  - 25Δ Skew < -5% (calls 비싸짐, 탐욕) → **숏 가산 또는 신규 롱 보수화**
- **봇 활용**: 일 1회 fetch → 일일 바이어스 가산 점수에 반영

### 1-8. Options Gamma Exposure (GEX)

- **데이터**: Deribit option chain → strike별 OI × Γ × 100 × spot² 합산
- **메커니즘**:
  - 양(+) gamma 우세 → 마켓메이커 hedging이 변동성 억제 → 박스권
  - 음(-) gamma 우세 → 가격 움직임 증폭 → 추세 가속
- **매매 신호**:
  - 음 gamma 환경 + Breakdown / TrendPullback 시그널 → **포지션 사이즈 ×1.2** (추세 가속)
  - 양 gamma + 가격이 peak GEX strike 근접 → **신규 진입 보수** (자석 효과)
- **구현 부담**: 옵션 OI 수집 + Γ 계산 필요 → P2 우선순위

### 1-9. 10년물 국채 수익률 (FRED `DGS10`)

- **데이터**: FRED API 무료
- **매매 신호**:
  - 10Y -10bp 이상 하루 급락 + BTC 1h EMA20 위 → **롱 가산** (유동성 완화 기대)
  - 10Y +15bp 이상 하루 급등 (인플레 우려) + 1h LH → **숏 가산**
- **봇 활용**: 일일 바이어스 레포트에 macro factor 추가

### 1-10. Gold (XAUUSD, yfinance)

- **상황**: 2026 기준 BTC-Gold 30일 rolling corr ≈ 0.1 (낮음). 안정적 신호로 부적합.
- **활용 한정**: Gold 급등 + DXY 급락 동시 발생 시 "risk-off" 환경 → 신규 진입 보수화 필터로만 사용
- **신규 엔진 후보 X** (상관 불안정)

### 1-11. WTI 원유

- **2026 BTC-WTI 30d corr**: -0.23 (regime-dependent)
- **매매 신호**: WTI +5% 이상 1주 급등 → 인플레 우려 → BTC 숏 환경 형성
- **활용**: 일일 바이어스에 풋 factor 추가. 단독 엔진 X.

### 1-12. Google Trends "Bitcoin"

- **데이터**: `pytrends` 라이브러리 (무료, unofficial)
- **매매 신호**:
  - 검색량 < 40 + 가격 > 200d EMA → **롱 가산** (retail 미진입, 상승여력)
  - 검색량 WoW +80% → **숏 가산** (FOMO 정점, 83% 케이스 직후 조정)
- **주의**: pytrends rate limit 매우 빡셈. 일 1회 호출 권장.

### 1-13. LunarCrush Galaxy Score

- **데이터**: LunarCrush API (free tier 제한적, 일부 키 필요)
- **매매 신호**:
  - Galaxy Score > 80 + 가격 신고가 근접 → **숏 가산** (sentiment 과열)
  - Galaxy Score < 50 + 가격 swing low → **롱 가산**
- **우선순위**: free tier 한계로 P3 (선택 사항)

### 1-14. NewsAPI / CryptoPanic 헤드라인 sentiment

- **현황**: social_monitor_client 이미 존재
- **매매 신호**:
  - 24h "ETF approval / institutional buying" 키워드 cluster → 롱 가산
  - 24h "hack / SEC lawsuit / Mt.Gox" 부정 키워드 cluster → 숏 가산 / 진입 차단
- **봇 활용**: 일일 바이어스 가산 점수에 반영 (단독 엔진 X)

### 1-15. CoinGecko BTC.D / Stablecoin Market Cap (이미 활용)

- 본 조사 범위 외 (Step 5/16에서 처리)

---

## 2. 봇 추가 가능 신규 시그널 엔진 후보

| # | 엔진 이름 | 진입 조건 | SL | TP | 외부 데이터 | 무료? | 우선순위 |
|---|---|---|---|---|---|---|---|
| 1 | FearGreedExtreme | F&G ≤ 20 + 1d 반전 캔들 (engulfing / hammer) → BTC long | swing low - 0.5×ATR | 1d EMA20 / 2R | Alternative.me | ✅ 무료 | **P0** |
| 2 | FearGreedExtreme (short) | F&G ≥ 80 + 1d shooting star / bearish engulfing → BTC short | swing high + 0.5×ATR | 1d EMA20 / 2R | Alternative.me | ✅ 무료 | **P0** |
| 3 | FOMCBlackout | FOMC 발표 -2h ~ +30m 윈도우 신규 진입 차단 (필터) | (필터) | (필터) | FRED + 하드코딩 | ✅ 무료 | **P0 (안전망)** |
| 4 | CPIBlackout | CPI/PPI 발표 -30m ~ +10m 신규 진입 차단 (필터) | (필터) | (필터) | FRED + 하드코딩 | ✅ 무료 | **P0 (안전망)** |
| 5 | DXYBreakdownLong | DXY 일봉 5d -1.5% + BTC 1h EMA50 위 + 1h 양봉 close → long | -1×ATR | 1.5R / 1h EMA200 | yfinance DXY | ✅ 무료 | **P1** |
| 6 | DXYBreakoutShort | DXY 일봉 5d +1.5% + BTC 1h LH + 1h 음봉 close → short | +1×ATR | 1.5R | yfinance DXY | ✅ 무료 | **P1** |
| 7 | VIXSpikeReversion | VIX ≥ 30 → 다음 4h VIX 하락 전환 + BTC 1d swing low confirm → long | swing low | 1d EMA20 | yfinance VIX | ✅ 무료 | **P1** |
| 8 | DVOLContraction | DVOL < 40 (z-score < -1) + 15m BB squeeze + 1h EMA20 break → 방향 추종 | swing high/low | 2×ATR | Deribit public | ✅ 무료 | **P1** |
| 9 | DVOLSpikeRiskOff | DVOL 24h Δ ≥ +30% → 신규 진입 차단 + 기존 포지션 사이즈 50% 축소 (필터) | (필터) | (필터) | Deribit public | ✅ 무료 | **P1** |
| 10 | MaxPainMeanReversion | 월말 만기 -24h ~ 0h: spot이 max pain 대비 ±2% 괴리 → max pain 방향 진입 | swing 외 0.5×ATR | max pain 도달 | Deribit public | ✅ 무료 | **P2** |
| 11 | SkewExtremeLong | 25Δ Skew > +12% (extreme put bid, 공포) + 1h swing low + RSI < 35 → long | swing low - 0.5×ATR | 1.5R | Deribit public | ✅ 무료 | **P2** |
| 12 | SkewExtremeShort | 25Δ Skew < -8% (call bid 과열) + 1h LH + RSI > 70 → short | swing high + 0.5×ATR | 1.5R | Deribit public | ✅ 무료 | **P2** |
| 13 | GammaFlipBoost | net GEX 음수 영역 진입 + 기존 Breakdown/TrendPullback 시그널 → 포지션 ×1.2 | (가산) | (가산) | Deribit public 가공 | ✅ 무료 | **P2** |
| 14 | Yield10YDropLong | FRED DGS10 1d -10bp 이상 + BTC 1h EMA20 위 + 1h 양봉 close → long | -1×ATR | 1.5R | FRED | ✅ 무료 | **P2** |
| 15 | GoogleTrendsRetailGap | search interest < 40 + 가격 > 200d EMA + 4h 양봉 → long (mid-cycle 진입) | swing low | 200d EMA × 1.05 | pytrends | ✅ 무료 | **P3** |
| 16 | GoogleTrendsFOMOPeak | search interest WoW +80% + 1h shooting star → short | swing high | 1.5R | pytrends | ✅ 무료 | **P3** |
| 17 | NewsClusterRiskOff | 24h 부정 키워드 cluster ≥ 3건 (hack/SEC/regulation) → 신규 long 차단 + short 가산 | (필터/가산) | - | NewsAPI/CryptoPanic | ✅ 무료 | **P2** |
| 18 | LunarCrushGalaxyExtreme | Galaxy Score > 85 + 가격 신고가 ±1% → short / < 45 + swing low → long | swing high/low | 1.5R | LunarCrush free | 일부 무료 | P3 |

---

## 3. 즉시 구현 권장 Top 3

### Top 1. **FearGreedExtreme (롱/숏 양방향)** — P0

- **이유**:
  1. Alternative.me API 완전 무료, 키 불필요, 5분 캐시 (rate limit 부담 없음)
  2. 백테스트 근거 명확 (2018~2025 F&G ≤25 진입 +1,145%)
  3. 구현 난이도 최저: HTTP GET 1회 + 1d 캔들 반전 패턴 (engulfing/hammer) 결합
  4. 기존 `engine/observe/analysis/reversal_candle.py`와 자연스럽게 결합 가능
  5. 일일 바이어스 레포트에도 가산 점수로 즉시 활용 가능
- **구현 위치 제안**: `engine/observe/scanner/fear_greed_client.py` 신규 + `engine/decide/signal/fear_greed_extreme.py` 신규

### Top 2. **FOMCBlackout / CPIBlackout (필터형 안전망)** — P0

- **이유**:
  1. 봇 정책 "안전 우선"에 완벽 부합 — 알파 추구 X, 손실 회피 O
  2. 역사적 데이터 명확: FOMC 후 8/9 케이스 평균 -11%, CPI 첫 5분 알고 프론트런
  3. event_calendar_client 인프라 이미 존재 → 일정 조회 로직 재사용
  4. risk_engine에 게이트 추가만으로 구현 완료 (신규 시그널 엔진 없음)
  5. 모든 11개 기존 엔진이 자동 보호됨
- **구현 위치 제안**: `engine/risk/risk/event_blackout_gate.py` 신규 + risk_engine에서 호출

### Top 3. **DVOLContraction / DVOLSpikeRiskOff** — P1

- **이유**:
  1. Deribit public API 무료, 인증 불필요
  2. DVOL은 BTC 옵션 시장 90% 거래되는 Deribit 기준 → 신뢰도 최상
  3. 기존 VolatilityContraction (BB 스퀴즈) 엔진과 자연스럽게 결합 (15m 가격 + 30d IV)
  4. SpikeRiskOff는 리스크 매니지먼트로 즉시 가치 발생 (포지션 사이즈 동적 축소)
  5. 추가 의존성 없음 (`requests` 만으로 호출 가능)
- **구현 위치 제안**: `engine/observe/scanner/deribit_dvol_client.py` 신규 + `engine/decide/signal/dvol_contraction.py` 신규

---

## 4. 구현 시 공통 주의사항

- **단독 진입 금지**: Sentiment/Macro 지표는 노이즈가 크므로, 기존 가격 액션 시그널과 AND 결합.
- **graceful degradation**: 외부 API 실패 시 None 반환 (기존 social_monitor_client 패턴 유지).
- **캐싱 필수**: Alternative.me 5분 / Deribit 1분 / FRED 1시간 / Google Trends 24시간.
- **타임존**: FOMC = 미국 동부 14:00 ET = KST 04:00 (서머타임 시) / 03:00 (표준시). CPI = ET 08:30 = KST 22:30 (DST) / 21:30. 발표 시각 KST 변환 시 DST 여부 반드시 확인.
- **킬스위치 통합**: BlackoutGate는 `engine/risk/risk/kill_switch.py`의 `should_block_entry()`와 동일 레벨에서 동작하도록 통합.
- **테스트**: `tests/` 디렉토리에 mock HTTP 응답 기반 단위 테스트 추가 (실 네트워크 의존 X).

---

## 5. 참고 URL

1. [Alternative.me Fear & Greed API Docs](https://alternative.me/crypto/api/)
2. [How A Bitcoin Fear And Greed Index Trading Strategy Beats Buy And Hold (Bitcoin Magazine)](https://bitcoinmagazine.com/markets/how-a-bitcoin-fear-and-greed-index-trading-strategy-beats-buy-and-hold-investing)
3. [DXY vs Bitcoin Correlation Shift (OSL)](https://www.osl.com/hk-en/academy/article/the-us-dollar-index-vs-bitcoin-why-the-inverse-correlation-matters)
4. [VIX vs Bitcoin: Decoding Volatility (Medium)](https://medium.com/crypto-signals-one/vix-vs-bitcoin-decoding-volatility-to-anticipate-crypto-swings-11fab5617e68)
5. [Bitcoin Reaction Around FOMC Meetings (Blockonomi)](https://blockonomi.com/bitcoins-reaction-around-fomc-meetings-a-history-of-pullbacks-and-price-drops/)
6. [FOMC Meetings Impact on Crypto (CoinGecko)](https://www.coingecko.com/learn/fomc-meetings-impact-on-crypto)
7. [DVOL - Deribit Implied Volatility Index (Deribit Insights)](https://insights.deribit.com/exchange-updates/dvol-deribit-implied-volatility-index/)
8. [Deribit API Documentation](https://docs.deribit.com/)
9. [BTC Options Max Pain Strategy (Arkham Intelligence)](https://info.arkm.com/research/crypto-trading-max-pain-price-theory-options-guide)
10. [BTC 25 Delta Skew (TheBlock)](https://www.theblock.co/data/crypto-markets/options/btc-option-skew-delta-25)
11. [BTC Gamma Exposure (InsiderFinance)](https://www.insiderfinance.io/gamma-exposure/BTC)
12. [Taker-Flow-Based Gamma Exposure (Glassnode)](https://insights.glassnode.com/gamma-exposure/)
13. [How CPI Affects Crypto (KuCoin)](https://www.kucoin.com/news/articles/how-does-cpi-affect-crypto-why-bitcoin-still-faces-volatility-after-cooling-inflation)
14. [How to Trade CPI Day: Crypto Playbook (Phemex)](https://phemex.com/blogs/how-to-trade-cpi-day)
15. [Google Trends Bitcoin Timing Strategy](https://bitcoinmood.app/google-trends-bitcoin-timing)
16. [LunarCrush Galaxy Score Metrics](https://help.lunarcrush.com/en/articles/5513009-what-metrics-are-available-on-lunarcrush)
17. [10-Year Treasury Yield Impact on Bitcoin (Investing.com)](https://www.investing.com/analysis/bitcoin-price-holds-near-80k-as-treasury-yields-pressure-risk-assets-200680419)
18. [Bitcoin vs WTI Crude Oil Correlation (AhaSignals)](https://ahasignals.com/cross-correlation/btc-oil/)
19. [Modeling Crypto Volatility during FOMC (SciRP)](https://www.scirp.org/journal/paperinformation?paperid=136168)
20. [Bitcoin vs Gold Correlation (NYDIG)](https://www.nydig.com/research/the-factors-driving-gold-and-bitcoin)
