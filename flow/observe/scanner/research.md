# flow/observe/scanner — 자료조사·아이디어 (research)

> 코드 = `engine/observe/scanner/` · 계획·완료보고서 = [plan.md](plan.md) · 인덱스 [flow/README](../../README.md).
> 자료조사·감사 findings 누적(날짜 역순 최신 위). 2-파일 규칙(plan↔research).

---

## 2026-06-22 — 미러 스윕 #3 감사 (21파일, 4-에이전트 병렬) + SOTA

### 감사 findings (researcher ×3 그룹, **전체 S0=0**, file:line)
**mainnet 경계 판정**: 21파일 전부 **무인증 공개 GET/WS**(klines·premiumIndex·openInterest·depth·trades·ticker·fundingRate·LSR·taker + wss markPrice/aggTrade/kline + Deribit/yfinance/CoinGecko/F&G/FRED/NewsAPI). grep(`signature|hmac|api_key|/order|/account|X-MBX-APIKEY`)=Binance 주문/계좌/서명 **0건**. CLAUDE.md §2 허용 경계 내 — 누수 없음.

**A. Binance 수집코어(6)**: S0=0.
- [S2] WS-CVD forming-bucket leak + 1-bar 정렬어긋남(`cvd_accumulator.get_bucket_deltas/get_cumulative_cvd` forming bucket 포함, REST/taker 는 드롭하는데 WS만 비대칭). **dormant**(`use_websocket_cvd=False`) → **toggle ON 시 S0 승격** = 선결조건.
- [S2] aggTrade 재연결 dedup 부재(`binance_ws_client._handle_aggtrade` agg-id 미추적) → CVD 이중집계. dormant.
- [S3] `compute_realtime_cvd` prod 0참조(dead). `_closed_candles` 짧은시리즈(≤1) forming 통과 edge.

**B. 대체데이터(7)**: S0=0.
- [S2] **stablecoin depeg → kill_switch 단일 더티틱($0.97 1건)으로 영구 all_block + auto-reset 없음**(`stablecoin_monitor.check_pegs/auto_trigger`, confirmation/hysteresis 전무). ★review_priority(kill_switch), 운영가용성.
- [S2] `cross_exchange.compute_cross_exchange` 무캐시 → daily_bias 호출당 4-API fan-out(usdkrw rate-limit 시 김프 전체 None).
- [S3] basis spot 정의 비일관(compute_basis=last price vs get_basis_pct=indexPrice). us_market intraday forming 일봉(소프트 prior). F&G stale age-cap 없음.

**C. 뉴스/이벤트(7)**: S0=0(1 S0-uncertain → 수정).
- ⭐[S0-uncertain→수정] social 미래 timestamp=fresh 통과(`social_monitor_client:137` + `daily_bias:201`) — A3 동류 lookahead-class. **F1/F3 수정**.
- [S2→수정] `_parse_iso` naive 반환 가능(RFC2822 무offset) → aware now 빼기 TypeError. **F2 수정**.
- [S2] news_classifier SSOT 미배선(prod 0참조) + direction 키워드셋 social_monitor 와 중복복붙. news 재설계 트랙.
- [S2] exchange_incident 공지경로 dead(`bot_app/loops.py:1391 auto_trigger()` 무인자 → hack/halt 자동kill 미동작). ★review_priority 배선결정.
- [S3] env 문서드리프트(`CRYPTO_NEWS_FEED_ENABLED` 코드 default "1" vs 문서 0). cryptopanic impact 스케일.
- 역할판정: news_feed(수집 producer)↔news_force_refresh(트리거 consumer)↔news_classifier(예정 SSOT·미배선) = 역할분리 타당, classifier 만 미배선.

### SOTA 생성리서치 (출처·hype판정·코드매핑)
> 트래커 노트 "provenance" 직격. 현 scanner = per-call staleness 가드(mark/last)·REST staleness meta·forming-drop·MAD-z(positioning)·glitch-skip(trigger_price)·청산스트림(infra/ws forceOrder)·Deribit skew/maxpain 존재.

**TOP (구현가능·observe-safe·record-only 토대=Stage1 가능)**:
- **T1 소스별 freshness 거버넌스**: `compute_staleness_meta`(binance_live_client) 를 전 소스(OI/LSR/funding/basis/skew/maxpain)로 확장 → MarketSnapshot `*_age_sec`/`*_is_stale` 부착, 하류 stale down-weight. 출처 OvalEdge/Seemore lineage 2025.
- **T2 경량 provenance**: 각 신호 `(source, as_of, age)` 메타 부착(dataclass field, 무거운 lineage 플랫폼 불요). 트래커 "provenance" 직접 해소.
- **T3 분포기반 ingest outlier 가드**(modified-z 0.6745·(x−med)/MAD, |z|>3.5 + local window): klines/mark glitch 거부. 기존 `positioning.divergence_zscore`(MAD) 재사용. 출처 Medium z-score/MDPI.
- **T4 candle timestamp-continuity 검증**: `_parse_kline` 후 인접봉 간격=`_INTERVAL_MINUTES` 검증, gap 로깅/backfill. network-free 단위테스트 가능.
- **T5 WS 재연결 backfill**: 재연결 시 마지막 ts 이후 REST backfill(`get_klines_range` 존재). 현 backoff 는 재연결만, 구간손실 복구 없음.

**TIER2**: U1 REST↔WS reconciliation(testnet 얇은 유동성 임계보정 필요)·U2 자체 GEX(Deribit `get_book_summary_by_currency` 무키 OI+greeks)·U3 diff-depth 1000-level 로컬북(현 20-level, 상태기계)·U4 멀티-venue OI(Bybit/OKX 공개)·U5 Hyperliquid 공개 WS/REST(직교 청산·유동성, 데이터소스로만).

**기각**: CoinGlass/Amberdata/CoinAPI 유료벤더(reference_external_api_audit 일치 — 공개 Deribit/Binance 자체산출 가능)·엔터프라이즈 lineage 플랫폼(과설계, dataclass로 충분)·winsorize flash-crash 필터(백테 전처리용, 실시간엔 MAD 적합)·ML 예측 통합(scope밖)·ccxt/python-binance(vetting gate, urllib 충분).

**출처**: [CoinAPI 2025](https://www.coinapi.io/blog/crypto-data-2025) · [Kaiko pricing](https://research.kaiko.com/insights/cryptos-pricing-problem-laid-bare) · [Binance local order book](https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams/How-to-manage-a-local-order-book-correctly) · [Deribit get_book_summary](https://docs.deribit.com/api-reference/market-data/public-get_book_summary_by_currency) · [Hyperliquid WS](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket/subscriptions) · [Modified z-score MAD](https://medium.com/@fawwazmts/z-score-and-modified-z-score-f689296e4d3a).

### F1/F2/F3 검증 (자급 — Codex 다운)
⚠️ Codex 검증 시도했으나 **프로세스 사망**(0 출력·00:38 정지·codex MCP 연결끊김 = 인증드롭/일몰 ~6/23 신호). 도리상 Codex 부재≠작업마비 → 자급검증으로 마감(모델-독립 아님 명시):
- **observe-only 확인**: F1/F3는 social TTL 필터(`social_monitor_client:137`·`daily_bias:201`), F2는 `_parse_iso` aware 강제. 전부 daily_bias **소프트 prior** 경로(방향 veto·주문·사이징 무관). order-path 미접촉.
- **lookahead 위생(개선 방향)**: 미래 timestamp 제외 = 누설 *차단*(악화 아님). social=과거 shock이라 미래=clock오차/bad-data → 제외 정당. ⚠️핵심 구분: event_hierarchy(macro 사전이벤트 미래=active)는 **건드리지 않음**(거긴 load-bearing) — social 전용만 보정.
- **회귀**: 5592 PASS(+6 `_parse_iso` 단위: RFC2822/ISO/Z/garbage aware 보장). F2 스모크=naive RFC2822→aware 확인.
- **한계**: 모델-독립 교차검수 없음(Codex 다운). 단 S2/S3 observe-hygiene 라 S0 위험 없음 → 진행. Codex 복구 시 최고위험만 사후 교차 가능.
