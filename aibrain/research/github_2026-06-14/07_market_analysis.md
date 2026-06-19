---
type: reference
title: "시장 분석 (온체인·오더플로우·펀딩/OI·센티먼트) — GitHub 자료 수집"
topic: market_analysis
collection: github-2026-06-14
updated: 2026-06-14
source: "GitHub WebSearch+WebFetch 수집·검증 (Claude 워크플로)"
tags: [research/github, topic/market_analysis]
---

# 시장 분석 (온체인·오더플로우·펀딩/OI·센티먼트) — GitHub 핫 자료

> **요약**: 우리는 이미 시장분석 코어(CVD 정밀/근사·spot-perp 정규화 불균형·오더북 imbalance·funding/OI/LSR/taker 분리 클라이언트·rolling z-score robust baseline anomaly·옵션 skew·청산 추정/재진입)를 풍부하게 보유하고 있어 대부분 자료는 '이미보유/부분보유'다. 진짜 훔칠 가치가 있는 갭은 (1) footprint/stacked-imbalance/HVN 같은 가격레벨별 체결량 클러스터링(우리 CVD는 시계열 누적뿐이라 zone_scenario 지지/저항을 '체결량 기반'으로 못 도출), (2) funding 속도 dr/dt=c·skew 같은 '펀딩이 앞으로 어디로 갈지' 선행 신호, (3) finBERT처럼 LLM 호출 없는 결정적 헤드라인 센티먼트 스칼라다. 직접 import 가능한 후보는 cryptofeed(정규화 스키마·LIQUIDATIONS/OI 파싱)와 finBERT 가중치이고, 나머지(flowsurface/orderflow-TS/heatmap)는 알고리즘만 이식 대상이다.

## ⭐ 먼저 볼 것
- **focus1691/orderflow (tiagosiebler 미러)** — Stacked imbalance·HVN→지지/저항 도출이 우리 zone_scenario에 무매칭인 핵심 갭, 동일 거래소 공개WS만 쓰는 명확한 구현이라 알고리즘 이식 1순위.
- **flowsurface-rs/flowsurface** — footprint·CVD·imbalance 계산의 가장 활발·검증된 오픈소스 레퍼런스, 우리 CVD/델타 정의 교차검증 ground-truth.
- **50shadesofgwei/funding-rate-arbitrage** — dr/dt=c·skew 펀딩 속도 추정 공식이 우리 funding 게이트의 '펀딩이 앞으로 어디로 갈지' 선행 신호로 새 가치.
- **ProsusAI/finBERT** — LLM 호출 없는 결정적 P(pos)−P(neg) 헤드라인 센티먼트 스칼라로 events.py news_sentiment 도먼트 게이트 정량화에 새 가치.

## 📦 자료 목록

### 1. [bmoscon/cryptofeed](https://github.com/bmoscon/cryptofeed) — ~2.9k ✅
- **분류**: library
- **한줄**: 40+ 거래소 웹소켓 데이터를 정규화해 funding·open_interest·liquidations·L2_BOOK·trades·candles 채널로 통일 제공하는 Python 피드 핸들러.
- **핵심 기법**: 통일 콜백 스키마(FUNDING/OPEN_INTEREST/LIQUIDATIONS/L2_BOOK/TRADES/TICKER/CANDLES 정규화), 웹소켓 우선 + REST 폴백 fallback 패턴, BinanceFutures open interest·liquidation 채널 구독, NBBO 합성 피드 집계, 백엔드 콜백 → Redis/Kafka/PostgreSQL/InfluxDB 영속화, Cython 핫패스 최적화
- **우리 프로젝트**: **부분보유** → `engine/observe/scanner/binance_live_client.py, engine/observe/scanner/binance_ws_client.py, engine/observe/scanner/taker_flow_client.py, engine/observe/scanner/market_data.py`
  - 우리 scanner들이 funding/OI/taker/CVD를 분리 fetch하고 binance_ws_client가 WS우선+REST fallback을 이미 구현(L24 'stale 시 REST fallback'), 단 cryptofeed의 통일 콜백 정규화 스키마(FUNDING/OI/LIQUIDATIONS/L2_BOOK 단일 디스패치)와 다거래소 어댑터는 미보유 — 정규화 계층·LIQUIDATIONS 채널 파싱이 차용 가치. · 우리 봇의 engine/observe/scanner 클라이언트들(binance_live_client·funding/OI/LSR/taker_flow/CVD/max_pain 분리 구현)이 정규화 스키마와 LIQUIDATIONS·OPEN_INTEREST 채널 처리를 차용하기 좋은 레퍼런스. 실거래 차단 정책과 무관한 read-only 마켓데이터 계층(CLAUDE.md §2 공개 GET 허용 경계)에 정확히 대응. binance.py exchanges 어댑터의 funding/OI 파싱·정규화 로직이 직접 참고 대상.

### 2. [flowsurface-rs/flowsurface](https://github.com/flowsurface-rs/flowsurface) — ~1.6k ✅
- **분류**: framework
- **한줄**: Binance·Bybit·Hyperliquid·OKX·MEXC 실시간 트레이드+L2를 footprint·heatmap(historical DOM)·CVD로 시각화하는 네이티브 차팅 앱(Rust, v0.8.8 2026-04).
- **핵심 기법**: Footprint candle(가격레벨별 bid/ask 체결량 클러스터링), Heatmap = 시계열 L2 오더북 + 라이브 트레이드 결합, CVD(누적 볼륨 델타) 계산, tick-based / time-based 인터벌 양쪽 집계, price grouping(틱 묶음) 파라미터화, DOM/Ladder L2 + 체결량 오버레이
- **우리 프로젝트**: **부분보유** → `engine/observe/analysis/order_flow.py, engine/observe/scanner/cvd_accumulator.py, engine/observe/analysis/cvd_imbalance.py, engine/decide/signal/spot_perp_cvd_signal.py`
  - CVD는 캔들근사(order_flow.compute_cvd_series)+tick정밀(cvd_accumulator is_buyer_maker)+spot/perp 정규화 불균형(cvd_imbalance.net_taker_imbalance)까지 보유하나, footprint candle(가격레벨별 bid/ask 체결량 클러스터)·heatmap(시계열 L2 DOM)은 grep 무매칭(footprint/HVN 우리코드 없음) — zone_scenario 체결량존 도출에 footprint 알고리즘 이식 가치. · 오더플로우(footprint·CVD·imbalance) 계산 로직의 가장 활발하고 검증된 오픈소스 레퍼런스. 우리 spot_perp_cvd_signal·taker_flow_client의 CVD/델타 정의와 가격레벨 imbalance 판정을 교차검증하는 ground-truth로 활용 가능. Rust라 직접 import는 불가하나 알고리즘·집계 정의 이식용. 코어는 같은 공개 거래소 API/WS만 사용(정책 안전).

### 3. [wangzhe3224/awesome-systematic-trading](https://github.com/wangzhe3224/awesome-systematic-trading) — ~4.3k ✅
- **분류**: awesome-list
- **한줄**: 시스테매틱 트레이딩 인프라(백테스트·알파·데이터소스·crypto) 큐레이션 리스트 — 별도 crypto_focus.md 포함, 라이브러리 품질 위주 선별.
- **핵심 기법**: Alpha Collections(Orderbook·microstructure 서브섹션), 백테스트 프레임워크 비교(Backtrader/Zipline/NautilusTrader/hftbacktest), Data Source(stocks·alternative·crypto) 카탈로그, crypto_focus.md 전용 크립토 자원 문서
- **우리 프로젝트**: **무관** → `없음`
  - 큐레이션 인덱스라 코드 차용 대상 아님 — NautilusTrader/hftbacktest 발굴용 후속 리서치 인덱스로만 가치(우리 engine/infra/backtest/simulator.py 이미 보유). · 다음 작업 설계 시 '검증된 라이브러리/데이터소스 어디 있나'를 넓게 매핑하는 출발점. NautilusTrader·hftbacktest 등 오더플로우/microstructure 백테스트 인프라 후보 발굴용. 직접 코드 차용보다는 후속 리서치 인덱스로 가치.

### 4. [ProsusAI/finBERT](https://github.com/ProsusAI/finBERT) — ~2.2k ✅
- **분류**: paper-impl
- **한줄**: BERT를 금융 코퍼스(Reuters TRC2)로 추가학습 + Financial PhraseBank로 파인튜닝한 금융 뉴스/헤드라인 3분류(positive/negative/neutral) 센티먼트 모델.
- **핵심 기법**: 도메인 적응 pretraining(금융 코퍼스) + downstream 파인튜닝, softmax 3-label(pos/neg/neutral) 출력, sentiment score = P(pos) − P(neg) 스칼라화, HuggingFace hub 사전학습 가중치 + 추론 스크립트(text→CSV 확률/라벨)
- **우리 프로젝트**: **적용가능** → `engine/risk/risk/news_sentiment_gate.py, engine/observe/scanner/social_monitor_client.py, engine/observe/scanner/news_feed.py`
  - 현재 news_sentiment_gate는 키워드→impact score(L11~16 hack=80/SEC=60 하드코딩) + LLM(ollama/gemini) 기반이고 finBERT류 결정적 P(pos)-P(neg) 스칼라 센티먼트는 grep 무매칭 — LLM 호출 없는 저비용 2차 정량 신호로 events.py news_sentiment 도먼트 게이트 정량화에 새 가치(크립토 슬랭 커버리지만 검증 필요). · 우리 봇의 news_feed/news_sentiment_gate·social_monitor_client는 현재 LLM(ollama/gemini)·키워드 severity 기반. FinBERT는 경량·결정적인 헤드라인 센티먼트 스코어(P(pos)−P(neg))를 LLM 호출 없이 제공 → news_sentiment(events.py 도먼트 게이트) 정량화나 LLM 결과 교차검증의 저비용 2차 신호로 적합. 단 일반 금융용이라 크립토 슬랭 커버리지는 검증 필요.

### 5. [pmaji/crypto-whale-watching-app](https://github.com/pmaji/crypto-whale-watching-app) — ~636 ✅
- **분류**: strategy-collection
- **한줄**: 오더북에서 대형 주문(고래)을 탐지·시각화하는 Python Dash 앱 — 단일가 고래 + 사다리형(splitted) 고래 클러스터 구분.
- **핵심 기법**: 단일 price-point 고래 탐지(가시 오더북 볼륨 ≥1% 임계), ladder 고래 = 동일 볼륨 중형주문이 가격 따라 증가하는 패턴 클러스터링, 오더북 볼륨 비중 기반 임계화, 5초 갱신 실시간 Dash/Plotly 버블 시각화
- **우리 프로젝트**: **부분보유** → `engine/observe/analysis/orderbook.py`
  - orderbook.py가 imbalance/iceberg/sweep 탐지는 보유(OrderbookReport.iceberg_buy_detected, sweep_buy)하나 단일가/사다리(ladder) 고래 클러스터링은 grep상 whale 전용 모듈 없음 — ≥1% 임계+ladder 클러스터 휴리스틱이 confluence_zone_map 유동성벽 판정에 보강 가치(구 GDAX 데이터소스는 제외, 알고리즘만). · 오더북 imbalance/liquidity wall 탐지의 휴리스틱(≥1% 임계, ladder 클러스터링)이 우리 scenario/zone 분석의 '유동성 벽·고래 흡수' 판정 룰 설계에 참고가치. 데이터소스가 구 GDAX라 그대로는 못 쓰고 임계/클러스터 알고리즘만 이식 대상. 유지보수 위주(활발한 신규개발은 아님).

### 6. [50shadesofgwei/funding-rate-arbitrage](https://github.com/50shadesofgwei/funding-rate-arbitrage) — ~180 ✅
- **분류**: strategy-collection
- **한줄**: Synthetix v3↔GMX 간 펀딩 스프레드를 탐지·델타중립 포지셔닝하는 펀딩 차익거래 봇 템플릿(Python, 활발).
- **핵심 기법**: 펀딩레이트 차분 탐지(임계 초과 스프레드), 델타-중립(양 거래소 상쇄 롱/숏) 포지셔닝, 펀딩 속도 추정 공식 dr/dt = c·skew(skew 기반 펀딩 진화 예측), 이벤트 드리븐 멀티 거래소 caller 모듈 + master controller 아키텍처, UUID 연결 포지션 추적 DB
- **우리 프로젝트**: **적용가능** → `engine/decide/signal/funding_flow.py, engine/decide/signal/funding_contrarian_signal.py, engine/decide/signal/tier1_funding_cliff.py`
  - 우리는 funding 절대값/중립/extreme 게이트는 풍부히 보유하나 dr/dt=c·skew 같은 '펀딩 속도 추정(앞으로 어디로 갈지)' 선행공식은 funding_flow.py 등 grep상 미보유 — funding_neg 출혈구간 선행회피에 신호로직만 차용 가치(델타중립 차익·DEX 발주 코드는 우리 범위 밖·정책상 차용 금지). · 차익거래 자체는 우리 방향성 봇 범위 밖이지만, dr/dt = c·skew 펀딩 속도 추정 공식과 펀딩 스프레드 임계 로직은 우리 funding 게이트(extreme funding 회피·funding_neg 출혈 구간)의 '펀딩이 앞으로 어디로 갈지' 선행 신호로 차용 가치. 멀티 거래소 caller+controller 패턴도 scanner 구조 참고. DEX 발주 코드는 정책상 차용 금지(read-only 신호 로직만).

### 7. [focus1691/orderflow (tiagosiebler 미러)](https://github.com/focus1691/orderflow) — ~74 ✅
- **분류**: library
- **한줄**: Binance·Bybit·OKX·Bitget·Gate.io 실시간 트레이드(WS)에서 Footprint Candle을 생성하는 오더플로우 서비스(TypeScript/NestJS).
- **핵심 기법**: Footprint Candle(가격레벨 체결량 집계) 빌드, Stacked Imbalance 탐지(bid-ask 볼륨 차 > 임계인 가격레벨 클러스터), High Volume Node(HVN) → 지지/저항 식별, TimescaleDB(PostgreSQL) 시계열 저장 + RabbitMQ candle-close 이벤트, Binance 백필 서비스(과거 데이터 재구성)
- **우리 프로젝트**: **적용가능** → `engine/observe/analysis/zone_scenario.py, engine/observe/analysis/confluence_zone_map.py, engine/observe/analysis/key_levels.py, engine/observe/analysis/volume_profile.py`
  - Stacked imbalance(연속 imbalance 클러스터)·HVN→지지/저항 도출이 grep 무매칭(stacked_imbalance/HVN 우리코드 없음) — 우리 zone_scenario/confluence_zone_map은 가격·구조 기반이라 '체결량 기반 지지·저항존' 판정 로직 부재. 동일 거래소 공개WS만 쓰는 명확한 구현이라 알고리즘 이식 1순위. · Stacked imbalance(연속 imbalance 클러스터)와 HVN 지지/저항 도출 로직이 명확히 구현돼 있어, 우리 zone_scenario/구조맵의 '체결량 기반 지지·저항 존' 판정에 직접 참고. 우리가 다루는 동일 거래소(Binance/Bybit/OKX) 공개 WS만 사용. TS라 알고리즘 이식용(직접 import 불가).

### 8. [Mohamed1756/Crypto-Liquidation-Feed](https://github.com/Mohamed1756/Crypto-Liquidation-Feed) — ~25 ✅
- **분류**: strategy-collection
- **한줄**: Binance·Bybit·OKX 청산 스트림 + 펀딩 + 크로스거래소 스프레드를 추적하고 cascade risk/market stress를 계량하는 브라우저 대시보드(TypeScript).
- **핵심 기법**: 실시간 청산 WS 스트림(perp markets), 롤링 통계 baseline 기반 anomaly detection(+ 선택적 TF.js autoencoder), market stress meter(cascade risk·chaos 지수), 펀딩 크로스거래소 스프레드 분석, minute-vector 파이프라인(라이브 스코어링 ↔ 오프라인 학습 공유)
- **우리 프로젝트**: **부분보유** → `engine/observe/scanner/market_data.py, engine/observe/analysis/divergence_baseline.py, engine/decide/signal/tier1_liquidation_reentry.py, engine/observe/analysis/cvd_imbalance.py`
  - 청산 재진입 시그널(tier1_liquidation_reentry forceOrder WS)·rolling robust baseline anomaly(divergence_baseline z-score, positioning MAD→σ)는 보유하나, market_data L432주석대로 우리 liquidation_usdt는 heuristic(forceOrders 미연결)이고 '크로스거래소 cascade stress meter'는 미보유 — 롤링baseline cascade risk 계량이 disaster_stop/레짐 stress 보강 신호로 가치. · 청산 cascade risk를 롤링 baseline anomaly로 계량하는 방식이 우리 liquidation/OI 이상치 → 변동성 게이트(disaster_stop·레짐 stress) 보강 신호로 참고가치. minute-vector(라이브/오프라인 공유) 패턴은 우리 observe→cohort 학습루프 구조와 철학 일치. TS·브라우저라 알고리즘만 이식.

### 9. [minchillo4/btc-liquidation-heatmap](https://github.com/minchillo4/btc-liquidation-heatmap) — ~0 (기법 참고용, 트랙션 없음) ✅
- **분류**: strategy-collection
- **한줄**: OI 이상치를 탐지해 레버리지별 청산가를 매핑하고 미해소 청산존을 시계열 히트맵으로 누적하는 Python 도구(트랙션 낮음, 기법 참고용).
- **핵심 기법**: 60시간 롤링 평균 대비 |ΔOI| 이상치 3-tier(H3/H2/H1) 분류 — 포지션 신규개설만 카운트, 이상치별 레버리지(5×~100×) 청산가 산출 + severity 가중, 90개 가격빈에 OI 분산; 가격이 빈 통과 시 reset(=청산 발생 신호), 가격·OI 동시 변동으로 net long/short 포지션 흐름 분류
- **우리 프로젝트**: **적용가능** → `engine/observe/analysis/liquidation_map.py`
  - liquidation_map.py는 레버리지별 청산가 추정은 보유하나 'ΔOI 이상치 3-tier 분류 + 가격빈 통과시 청산소진 누적(청산존 지도)'은 미보유(estimate_liquidation_zones는 평단가정 정적 추정) — OI anomaly→청산존 누적지도 알고리즘이 구체 청사진 가치(별0 토이라 코드 의존 금지·기법만, CoinAlyze 의존 제외). · ΔOI 이상치 3-tier 분류 + 레버리지별 청산가 역산 + '가격이 빈 통과 시 청산 소진' 누적 로직은 우리 OI/liquidation 분석을 '청산존 지도'로 확장할 때 구체 알고리즘 청사진. 단 별 0개·개인 토이라 코드 품질은 미검증 — 기법(공식·임계 구조)만 차용하고 그대로 의존 금지. CoinAlyze API 의존도 우리 환경과 다름.

### 10. [SpiralDevelopment/Awesome-Crypto-Trading](https://github.com/SpiralDevelopment/Awesome-Crypto-Trading) — ~191 ✅
- **분류**: awesome-list
- **한줄**: 크립토 트레이더용 자원·툴·봇 큐레이션 리스트(시장데이터 API·온체인 툴·봇 프레임워크·TA).
- **핵심 기법**: Data API 섹션(CCXT·CoinAPI·CryptoCompare·CoinGecko), On-chain/derivatives 분석 툴(Glassnode·Skew) 인덱스, 봇 프레임워크(Freqtrade 등) 목록, 이벤트 캘린더·트래커 자원
- **우리 프로젝트**: **무관** → `없음`
  - 큐레이션 리스트라 코드 차용 대상 아님 — Glassnode/Skew 온체인·파생 데이터소스 발굴 보조 인덱스로만 가치(우리 coingecko_client/deribit_skew_client 이미 일부 커버). · 온체인·파생 데이터소스(Glassnode/Skew/CryptoCompare) 후보를 한 곳에서 매핑하는 인덱스. 단 fetch 확인 결과 오더플로우·펀딩·실시간 센티먼트 전용 섹션은 약함(갭 존재) → 보조 인덱스로만. CoinGecko/CryptoCompare는 우리 event_calendar/social_monitor 데이터소스 확장 후보.

## 🔗 우리 프로젝트(CRYPTO_PROJECT) 매핑

| # | 자료 | 판정 | 우리 모듈 | 근거 |
|---|---|---|---|---|
| 1 | bmoscon/cryptofeed | 부분보유 | `engine/observe/scanner/binance_live_client.py, engine/observe/scanner/binance_ws_client.py, engine/observe/scanner/taker_flow_client.py, engine/observe/scanner/market_data.py` | 우리 scanner들이 funding/OI/taker/CVD를 분리 fetch하고 binance_ws_client가 WS우선+REST fallback을 이미 구현(L24 'stale 시 REST fallback'), 단 cryptofeed의 통일 콜백 정규화 스키마(FUNDING/OI/LIQUIDATIONS/L2_BOOK 단일 디스패치)와 다거래소 어댑터는 미보유 — 정규화 계층·LIQUIDATIONS 채널 파싱이 차용 가치. |
| 2 | flowsurface-rs/flowsurface | 부분보유 | `engine/observe/analysis/order_flow.py, engine/observe/scanner/cvd_accumulator.py, engine/observe/analysis/cvd_imbalance.py, engine/decide/signal/spot_perp_cvd_signal.py` | CVD는 캔들근사(order_flow.compute_cvd_series)+tick정밀(cvd_accumulator is_buyer_maker)+spot/perp 정규화 불균형(cvd_imbalance.net_taker_imbalance)까지 보유하나, footprint candle(가격레벨별 bid/ask 체결량 클러스터)·heatmap(시계열 L2 DOM)은 grep 무매칭(footprint/HVN 우리코드 없음) — zone_scenario 체결량존 도출에 footprint 알고리즘 이식 가치. |
| 3 | wangzhe3224/awesome-systematic-trading | 무관 | `없음` | 큐레이션 인덱스라 코드 차용 대상 아님 — NautilusTrader/hftbacktest 발굴용 후속 리서치 인덱스로만 가치(우리 engine/infra/backtest/simulator.py 이미 보유). |
| 4 | ProsusAI/finBERT | 적용가능 | `engine/risk/risk/news_sentiment_gate.py, engine/observe/scanner/social_monitor_client.py, engine/observe/scanner/news_feed.py` | 현재 news_sentiment_gate는 키워드→impact score(L11~16 hack=80/SEC=60 하드코딩) + LLM(ollama/gemini) 기반이고 finBERT류 결정적 P(pos)-P(neg) 스칼라 센티먼트는 grep 무매칭 — LLM 호출 없는 저비용 2차 정량 신호로 events.py news_sentiment 도먼트 게이트 정량화에 새 가치(크립토 슬랭 커버리지만 검증 필요). |
| 5 | pmaji/crypto-whale-watching-app | 부분보유 | `engine/observe/analysis/orderbook.py` | orderbook.py가 imbalance/iceberg/sweep 탐지는 보유(OrderbookReport.iceberg_buy_detected, sweep_buy)하나 단일가/사다리(ladder) 고래 클러스터링은 grep상 whale 전용 모듈 없음 — ≥1% 임계+ladder 클러스터 휴리스틱이 confluence_zone_map 유동성벽 판정에 보강 가치(구 GDAX 데이터소스는 제외, 알고리즘만). |
| 6 | 50shadesofgwei/funding-rate-arbitrage | 적용가능 | `engine/decide/signal/funding_flow.py, engine/decide/signal/funding_contrarian_signal.py, engine/decide/signal/tier1_funding_cliff.py` | 우리는 funding 절대값/중립/extreme 게이트는 풍부히 보유하나 dr/dt=c·skew 같은 '펀딩 속도 추정(앞으로 어디로 갈지)' 선행공식은 funding_flow.py 등 grep상 미보유 — funding_neg 출혈구간 선행회피에 신호로직만 차용 가치(델타중립 차익·DEX 발주 코드는 우리 범위 밖·정책상 차용 금지). |
| 7 | focus1691/orderflow (tiagosiebler 미러) | 적용가능 | `engine/observe/analysis/zone_scenario.py, engine/observe/analysis/confluence_zone_map.py, engine/observe/analysis/key_levels.py, engine/observe/analysis/volume_profile.py` | Stacked imbalance(연속 imbalance 클러스터)·HVN→지지/저항 도출이 grep 무매칭(stacked_imbalance/HVN 우리코드 없음) — 우리 zone_scenario/confluence_zone_map은 가격·구조 기반이라 '체결량 기반 지지·저항존' 판정 로직 부재. 동일 거래소 공개WS만 쓰는 명확한 구현이라 알고리즘 이식 1순위. |
| 8 | Mohamed1756/Crypto-Liquidation-Feed | 부분보유 | `engine/observe/scanner/market_data.py, engine/observe/analysis/divergence_baseline.py, engine/decide/signal/tier1_liquidation_reentry.py, engine/observe/analysis/cvd_imbalance.py` | 청산 재진입 시그널(tier1_liquidation_reentry forceOrder WS)·rolling robust baseline anomaly(divergence_baseline z-score, positioning MAD→σ)는 보유하나, market_data L432주석대로 우리 liquidation_usdt는 heuristic(forceOrders 미연결)이고 '크로스거래소 cascade stress meter'는 미보유 — 롤링baseline cascade risk 계량이 disaster_stop/레짐 stress 보강 신호로 가치. |
| 9 | minchillo4/btc-liquidation-heatmap | 적용가능 | `engine/observe/analysis/liquidation_map.py` | liquidation_map.py는 레버리지별 청산가 추정은 보유하나 'ΔOI 이상치 3-tier 분류 + 가격빈 통과시 청산소진 누적(청산존 지도)'은 미보유(estimate_liquidation_zones는 평단가정 정적 추정) — OI anomaly→청산존 누적지도 알고리즘이 구체 청사진 가치(별0 토이라 코드 의존 금지·기법만, CoinAlyze 의존 제외). |
| 10 | SpiralDevelopment/Awesome-Crypto-Trading | 무관 | `없음` | 큐레이션 리스트라 코드 차용 대상 아님 — Glassnode/Skew 온체인·파생 데이터소스 발굴 보조 인덱스로만 가치(우리 coingecko_client/deribit_skew_client 이미 일부 커버). |

## 📝 메모
- 전 자료 verified=true (⚠️미검증 없음).
- 직접 import 가능 후보 2건: cryptofeed(정규화 스키마·LIQUIDATIONS/OI 파싱, Python), finBERT(HuggingFace 사전학습 가중치). 나머지(flowsurface=Rust, orderflow=TS, btc-liquidation-heatmap=Python 토이)는 알고리즘·집계 정의만 이식 대상.
- 정책 주의: 50shadesofgwei는 DEX(Synthetix/GMX) 발주 코드 포함 → read-only 신호 로직(dr/dt=c·skew)만 차용, 발주 경로는 정책상(CLAUDE.md §2 실거래 차단) 차용 금지.
- 품질 주의: minchillo4/btc-liquidation-heatmap은 별 0 개인 토이 + CoinAlyze API 의존 → 코드 그대로 의존 금지, 임계/공식 구조(기법)만 차용.
- 데이터소스 주의: pmaji/crypto-whale-watching-app은 구 GDAX 데이터소스라 그대로 못 쓰고 임계(≥1%)·ladder 클러스터 알고리즘만 이식.
- 인덱스 2건(awesome-systematic-trading, Awesome-Crypto-Trading)은 코드 차용 X, 후속 리서치(NautilusTrader/hftbacktest·Glassnode/Skew 데이터소스 발굴) 보조 인덱스로만.
