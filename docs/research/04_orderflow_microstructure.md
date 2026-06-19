# Order Flow / Microstructure 심화 조사 (2026-05-16)

> 본 문서는 CRYPTO_PROJECT 봇에 추가할 수 있는 Order Flow / 마이크로스트럭처 기반
> 신규 시그널 엔진 후보를 정리합니다.
> 기존 엔진(TrendPullback, Breakdown, VolatilityContraction, LiquidationRecover,
> FundingFlow, FibonacciPullback, MomentumBurst, ElliottWave, VWAPReclaim,
> CVDDivergence, FundingContrarian)과 중복되지 않는 후보만 다룹니다.

---

## 0. 봇 가용 데이터 베이스라인 (2026-05-16)

| 카테고리 | 모듈 / 스트림 | 활용 가능 |
|---|---|---|
| K-line REST | `binance_live_client.py` | 15m/1h/4h/1d 캔들 |
| aggTrade WS | `binance_ws_client.py` | 체결 단위 taker side → CVD |
| markPrice WS | `binance_ws_client.py` | 마크가 + 펀딩 |
| depth WS | (미사용) `<symbol>@depth20@100ms` | 호가 5/10/20 level |
| forceOrder WS | (미사용) `!forceOrder@arr` | 실시간 강제청산 |
| OI REST | `binance_live_client.py` | `/fapi/v1/openInterest` |
| Top Trader Long/Short Ratio REST | (미사용) `/futures/data/topLongShortPositionRatio` | 상위 20% 계정 포지션비 |
| Volume Profile | `volume_profile.py` (POC/VAH/VAL) | 4h/1d 단위 |
| Liquidation Map | `liquidation_map.py` (레버리지 zone 추정) | 25x/50x/100x cluster |
| Order Flow | `order_flow.py` (CVD, 간이 OFI) | 캔들 기반 |

→ **추가 구현 필요 스트림**: `depth20`, `!forceOrder@arr`, Top Trader Ratio REST.

---

## 1. 핵심 기법 정리

### 1.1 Bookmap-style Liquidity Heatmap
- **정의**: 호가창 두께를 시계열로 시각화. 큰 limit-order 벽이 지지/저항.
- **검증 트리거**: 가격이 두꺼운 호가 벽에 접근 → 흡수(absorption) 발생 시 반전, 관통 시 stop hunt 신호.
- **봇 적용**: `depth20@100ms` WS 구독 → bid/ask 각 5레벨 누적 수량 시계열 보관 → "wall" = (현재 평균 호가 두께 × N배) 이상.
- 참고: Bookmap 공식 문서, "Master Order Book Heatmaps" Techicy.

### 1.2 Stop Hunt / Liquidity Grab (Sweep)
- **정의**: 직전 swing low/high를 wick으로 1~3% 거짓 이탈 후 빠르게 회복.
- **수치 룰**:
  - 15m 캔들 low가 직전 20봉 swing low를 0.3~1.5% 하회
  - 같은 캔들 close가 swing low 위로 회복
  - wick 거래량이 최근 20봉 평균의 2배 이상
  - aggTrade 기준 taker SELL 비중 70% 이상이었으나 가격이 반등 → absorption 확인
- **참고**: ATAS, Phemex Academy, FXOpen MarketPulse.

### 1.3 Orderbook Imbalance (OBI)
- **정의**: 상위 N레벨 bid/ask 수량비. `OBI = (B - A) / (B + A)`.
- **수치 룰**: 5레벨 합산 `OBI > +0.5` & 마크가 1분 변화 > 0 → 단기 롱 추세 지속 확률 ↑.
- **검증**: hftbacktest 문서/efmaefm 논문 (2025), 수십 초~1분 지평선에서 양의 기대값.

### 1.4 Absorption (대량 흡수)
- **정의**: 큰 taker 압력에도 가격이 움직이지 않는 구간 = 반대편 limit이 흡수 중.
- **수치 룰**: 1분 윈도우 내 taker SELL 누적 ≥ X USDT, 같은 윈도우 가격 변화 < 0.1% → buy absorption.
- **봇 적용**: aggTrade 1분 버킷 → ΔP / Σtaker_qty 비율이 정상보다 낮으면 absorption flag.

### 1.5 Iceberg Order 감지
- **정의**: 같은 가격 레벨에서 limit이 반복 refill.
- **수치 룰**: depth WS에서 동일 price-level에서 매 100ms마다 사이즈가 X 이상으로 복원되는 패턴이 N회 이상.
- **난이도**: 데이터 노이즈 큼, 보조 필터로만 활용 권장.

### 1.6 Liquidation Cascade Fade
- **정의**: 단기간 대규모 강제청산 → 가격 over-extension → 반대 진입.
- **수치 룰**:
  - 1분 윈도우 내 `!forceOrder` 누계 |notional| ≥ 5M USDT (BTC 기준)
  - 1분 가격 변동 ≥ 2 × ATR(15m)
  - 1분 마감 후 close 반전 (롱 청산 캐스케이드면 hammer)
  - 진입은 다음 캔들 open, SL은 직전 wick 외부

### 1.7 Anchored VWAP (AVWAP) Reclaim
- **정의**: 사용자 지정 anchor 시점부터 누적 VWAP. CRYPTOBOT은 자동 anchor 선택.
- **anchor 후보**: ① 최근 swing high/low ② FOMC/CPI 발표 캔들 ③ 일봉 신고가/신저가 ④ 큰 청산 캔들.
- **수치 룰**: 가격이 AVWAP 아래에 있다가 회복하면서 close 종가가 1× AVWAP-σ 위 → 롱.
- **참고**: TrendSpider, Alphatrends, Optimus Futures.

### 1.8 Naked POC Magnet / Fade
- **정의**: 과거 일/주 POC 중 재방문 안 된 레벨. 약 80%가 10거래일 내 재방문.
- **수치 룰 (Magnet)**: 현재가 ±3% 이내에 Naked POC 존재 → 방향 진입, TP = Naked POC.
- **수치 룰 (Fade)**: 가격이 Naked POC에 도달 후 첫 거부 캔들(반전 패턴) → 반대 방향 단기 진입.

### 1.9 Single Print / Low Volume Node 돌파
- **정의**: Volume Profile 상 거래 거의 없는 구간(LVN). 진입 시 가격이 빠르게 통과.
- **수치 룰**: 가격이 LVN 진입 + 15m 캔들 종가가 LVN 반대편 도달 → 다음 LVN/HVN까지 추세.

### 1.10 Top Trader Long/Short Contrarian
- **정의**: 상위 20% 계정의 포지션 비율이 극단치 → 평균회귀.
- **수치 룰**: `topLongShortPositionRatio ≥ 3.0` 또는 `≤ 0.4` 인 상태가 4시간 이상 + 펀딩비 동조 → 역방향.
- **참고**: Binance 공식 API, severin-richner GitHub bot.

### 1.11 OI Squeeze (Open Interest 급증 + 가격 횡보)
- **정의**: OI가 단기간 X% 이상 급증하지만 가격이 좁은 박스 → 방향 폭발 임박.
- **수치 룰**:
  - OI 4시간 변동 ≥ +8%
  - 같은 4시간 동안 가격 변동률 ≤ ±1.5%
  - Bollinger Band Width 30봉 최저 25% 분위 이내
  - 펀딩비 음수면 short squeeze 가능성 ↑, 양수면 long squeeze.
- 진입은 박스 돌파 캔들 마감 시.

### 1.12 Funding Settlement Window Drift
- **정의**: 8시간 정산 (00/08/16 UTC) 직전 15~30분에 펀딩비 극단이면 reverse 매매 압력.
- **수치 룰**: 정산 15분 전 |funding| ≥ 0.05% & OI 증가 정체 → 정산 후 30분 평균회귀.

---

## 2. 신규 시그널 엔진 후보 (요약 표)

| # | 엔진 이름 | 사이드 | 진입 조건 | SL | TP | 외부 데이터 | 우선순위 |
|---|---|---|---|---|---|---|---|
| 1 | **StopHuntReversal** | 양방향 | 20봉 swing low/high를 wick 0.3~1.5% 거짓 이탈 + 종가 회복 + wick 거래량 ≥ 2× MA20 + aggTrade taker 흡수 확인 | 거짓 이탈 wick 외부 0.2×ATR | 1.5R / 3R | aggTrade WS | **P0** |
| 2 | **LiquidationCascadeFade** | 역방향 | 1분 내 `!forceOrder` 누계 |notional| ≥ 5M USDT + 1분 가격 변동 ≥ 2×ATR(15m) + 반전 캔들 | 청산 캐스케이드 wick 외부 | 1.5R | forceOrder WS | **P0** |
| 3 | **OISqueezeBreakout** | 돌파 방향 | OI 4h Δ ≥ +8% & 가격 4h Δ ≤ ±1.5% & BBW 30봉 25%분위 이내 → 박스 돌파 캔들 마감 | 박스 반대편 | 박스 폭 × 2 | OI REST | **P0** |
| 4 | **OrderbookImbalanceMomentum** | 양방향 | depth 5레벨 OBI > +0.5 (롱) 또는 < -0.5 (숏) 3분 지속 + 같은 방향 1m 가격 추세 | -1×ATR(5m) | 1R | depth20 WS | P1 |
| 5 | **AnchoredVWAPReclaim** | 양방향 | 최근 24h 내 swing low/이벤트 캔들 anchor AVWAP을 종가가 아래→위 회복 + 거래량 ≥ MA20 | AVWAP-1σ | AVWAP+2σ | 자체 계산 | P1 |
| 6 | **NakedPOCMagnet** | POC 방향 | 현재가 ±3% 이내 Naked POC + 같은 방향 1h 추세 (EMA20>EMA50) | 진입가 -0.5×ATR | Naked POC | volume_profile.py | P1 |
| 7 | **AbsorptionReversal** | 흡수 반대 | 1분 taker 누계 ≥ X USDT & 가격 변동 < 0.1% + 직후 반대 방향 첫 매수/매도 우세 캔들 | 흡수 구간 외부 | 1.5R | aggTrade WS | P1 |
| 8 | **TopTraderContrarian** | 역방향 | Top Trader Position Ratio ≥ 3.0 또는 ≤ 0.4 가 4h 이상 지속 + 펀딩 동조 + 일 바이어스 비충돌 | 직전 swing 외부 | 1d ATR | Top L/S API | P2 |
| 9 | **SinglePrintBreakthrough** | 돌파 방향 | 가격이 LVN 진입 + 15m 종가가 LVN 반대편 도달 + 거래량 ≥ 1.5× MA20 | LVN 내부 | 다음 HVN | volume_profile.py | P2 |
| 10 | **FundingSettlementMeanReversion** | 역방향 | 정산 15분 전 |funding| ≥ 0.05% + OI 정체 → 정산 후 30분 반대 진입 | 0.5×ATR(15m) | 0.5R~1R | markPrice WS | P2 |
| 11 | **IcebergSupport** | (필터) | 동일 호가 레벨 N회 refill → 다른 엔진의 보조 confirmation으로만 사용 | - | - | depth WS | P3 |

---

## 3. 즉시 구현 권장 Top 3

### 3.1 StopHuntReversal (P0)
- **이유**: aggTrade WS 이미 봇에 구현 → 추가 인프라 0. 코인 24h 시장에서 swing sweep 빈도 매우 높고 false breakout 패턴은 학술/실전 모두 검증됨 (ATAS, FXOpen).
- **봇 정책 부합**: SL이 wick 외부로 명확 → 리스크 한정.
- **구현 위치**: `engine/decide/signal/stop_hunt_reversal.py` 신규.

### 3.2 LiquidationCascadeFade (P0)
- **이유**: `!forceOrder@arr` WS 무료, 1ms당 1건 throttle만 추가하면 됨. 기존 `LiquidationRecover`는 캔들 기반 추정이지만 본 엔진은 실시간 청산 노티셔널 기반 → 정밀도 ↑.
- **봇 정책 부합**: 진입은 캐스케이드 마감 후 → late entry가 보장되어 chase 위험 작음.
- **구현 위치**: `engine/observe/scanner/binance_ws_client.py`에 `!forceOrder@arr` 핸들러 추가, `engine/decide/signal/liquidation_cascade_fade.py` 신규.

### 3.3 OISqueezeBreakout (P0)
- **이유**: OI REST는 봇이 이미 호출 중. 가격 횡보 + OI 급증 → squeeze는 XT Exchange/Phemex 2026 보고서에서 강한 사전 신호로 인용. False breakout 회피 위해 OI 동반 확인이 핵심.
- **봇 정책 부합**: 진입은 마감 캔들 기준 → polling 5분 주기로 충분.
- **구현 위치**: `engine/decide/signal/oi_squeeze_breakout.py` 신규. `LiveMarketDataClient`에 4h 단위 OI 시계열 캐시 추가.

---

## 4. 신규 데이터 구독 작업 항목

| 작업 | 파일 | 비고 |
|---|---|---|
| `!forceOrder@arr` 핸들러 | `engine/observe/scanner/binance_ws_client.py` | 1초 throttle, 심볼별 1분 버킷 노티셔널 합산 |
| `<symbol>@depth20@100ms` 핸들러 | `engine/observe/scanner/binance_ws_client.py` | 5레벨 누적 큐 (메모리 10분) |
| Top Trader Long/Short Ratio | `engine/observe/scanner/binance_live_client.py` | `/futures/data/topLongShortPositionRatio` 5분 polling |
| OI 4h 시계열 캐시 | `engine/observe/scanner/market_data.py` | 1h polling, 4h rolling diff |
| AVWAP 계산 유틸 | `engine/observe/analysis/anchored_vwap.py` (신규) | anchor 자동 선택기 포함 |

---

## 5. 안전성/엣지 케이스 체크리스트

- depth WS 끊김 시 OBI 신호는 즉시 stale → `last_update_ms > 3s`이면 신호 보류.
- forceOrder 노티셔널 합산은 비정상 폭증 가능 → 1분 윈도우 cap (예: 50M USDT).
- AVWAP anchor가 너무 오래된 경우 (≥ 14d) 의미 약화 → 7d 이내 이벤트만 허용.
- Naked POC는 lookback 30~60일로 한정 (오래된 POC는 시장 구조 변화로 무력).
- Top Trader Ratio는 5분 간격 polling → 캐싱 후 rate limit (Weight 1) 모니터링.
- 모든 신규 엔진은 `kill_switch.should_block_entry()` 통과 후 진입 (정책 3 준수).

---

## 6. 참고 URL / 자료

1. [Order Flow Imbalance Signals: A Guide for High Frequency Traders — QuantVPS](https://www.quantvps.com/blog/order-flow-imbalance-signals)
2. [Explainable Patterns in Cryptocurrency Microstructure (arXiv 2602.00776, 2025)](https://arxiv.org/html/2602.00776v1)
3. [Order Flow and Cryptocurrency Returns — Anastasopoulos & Gradojevic (EFMA 2025)](http://www.efmaefm.org/0EFMAMEETINGS/EFMA%20ANNUAL%20MEETINGS/2025-Greece/papers/OrderFlowpaper.pdf)
4. [Market Making with Alpha — Order Book Imbalance (hftbacktest)](https://hftbacktest.readthedocs.io/en/latest/tutorials/Market%20Making%20with%20Alpha%20-%20Order%20Book%20Imbalance.html)
5. [Liquidity Grab in Trading — ATAS](https://atas.net/technical-analysis/liquidity-grab-in-trading-meaning-trading-strategy-and-pattern/)
6. [Stop-loss Hunting in Crypto — Phemex Academy](https://phemex.com/academy/what-is-stop-loss-hunting-in-crypto)
7. [Detecting Stop Runs Using CVD & Iceberg Absorption — Bookmap](https://bookmap.com/blog/detecting-stop-runs-using-cvd-and-iceberg-absorption-for-strategic-trading)
8. [Anchored VWAP Trading Strategies — TrendSpider](https://trendspider.com/learning-center/anchored-vwap-trading-strategies/)
9. [Volume Profile Trading: Naked POC & 5 Strategies — Buildix](https://www.buildix.trade/blog/volume-profile-trading-strategies-value-area-naked-poc-free-guide-2026)
10. [Binance Liquidation Order Streams (Developer Docs)](https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams/Liquidation-Order-Streams)
11. [Binance Top Trader Long/Short Position Ratio (Developer Docs)](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Top-Trader-Long-Short-Ratio)
12. [Bitcoin Futures Market Microstructure — XT Exchange (2026)](https://medium.com/@XT_com/bitcoin-futures-market-microstructure-liquidation-cascades-funding-regimes-and-open-interest-978b107b4889)
13. [Open Interest in Bitcoin Trading — Phemex 2026](https://phemex.com/academy/open-interest-bitcoin-trading-2026)
14. [severin-richner/binance-futures-top-traders-bot (GitHub)](https://github.com/severin-richner/binance-futures-top-traders-bot)
15. [Iceberg Orders Tracker — Bookmap KB](https://bookmap.com/knowledgebase/docs/KB-Bookmap-Wiki-Iceberg-Orders-Tracker)
