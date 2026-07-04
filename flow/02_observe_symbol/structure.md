---
type: design
status: active
updated: 2026-07-04
component: observe_symbol
tags: [crypto, observe, symbol, data, indicators, microstructure, ws, provenance, restructure]
---

# 02_observe_symbol — 구조도

> 이 심볼의 데이터·지표·실시간 상태가 지금 무엇인가를 답하는 **순수 관측층**(심볼별). 10-컴포넌트 재편(마스터맵 = `pipeline/tasks/2026-07-04_flow_10component_restructure.md`)의 02번. 이 파일 = 이 컴포넌트의 최종 형태 권위(plan=계획, research=근거).

## 1. 역할 (답하는 유일 질문)
"이 심볼의 데이터·지표·실시간 상태가 지금 무엇인가?" — **순수 관측·계산만.** klines/오더북/청산맵/LSR/funding + WS 틱을 수집·정규화하고 지표(EMA/RSI/ADX/ATR/BB)·미시구조(OBI/TFI/CVD)를 산출해 **심볼 상태벡터(record)**를 낸다. 방향 판단·진입 결정은 하지 않는다(그건 05·06·07). 모든 하류의 심볼 데이터 진입점 = **provenance의 뿌리**.

## 2. 입출력 계약
- 입력: Binance 공개 REST(klines/funding/OI/LSR/depth/taker) · WS(markPrice/aggTrade/kline/forceOrder) · Deribit skew/maxpain · CoinGecko/F&G.
- 출력: `MarketSnapshot`(symbol, mark_price, funding_rate, candles_15m/1h/4h/1d + 지표 + 미시구조 상태벡터). 안전 핵심 = **mainnet 공개 GET/WS 경계**(서명·주문 경로 0건, CLAUDE.md §2).
- 생산자→소비자: `LiveMarketDataClient.get_snapshot()`(SSOT, forming-drop) → 01_observe_market(레짐·phase 계산) · 03_levels(캔들·ATR) · 05_scenario · 07_entry가 소비. 로컬 재수집 금지, 이 SSOT 참조.

## 3. 결정 기준
- **순수 record**(방향·게이트 결정 없음): 상태벡터는 하류가 소비하는 재료.
- forming-drop 기본 ON — 모든 지표/CVD 입력 closed-only(lookahead 차단).
- mainnet 경계: 무인증 공개 GET/WS only. `signature|hmac|api_key|/order|/account` 경로 0건.
- kill 트리거는 fail-closed 방향(stablecoin depeg 등 — 안전측).
- 미시구조 hard-block(micro_score OBI)은 *신호 차단*(보수적)뿐, 사이징/레버리지 직접 미유입.

## 4. 하위 모듈 (최종 형태)
- 데이터 수집 코어 — binance_live_client(공개 REST) · binance_ws_client(WS) · market_data(LiveMarketDataClient 통합 SSOT)
- 지표 — indicators(EMA/RSI/ADX/ATR/BB/Stoch/Supertrend)
- 미시구조 — orderbook · cvd_imbalance · microstructure_signal(OBI/TFI/CVD/LSR) · positioning(MAD-z divergence)
- 청산·포지셔닝 — liquidation_map(forward cluster) · positioning
- 시장맥락(심볼 분류) — market_context tier/sector/micro_score · Amihud illiquidity(record-only)
- 유니버스·저지연 — universe 필터 소비 · fast_path_runner[걸침 06_reactive]

## 5. 현재 구현 파일 매핑 (조사 근거 = engine 51 귀속, 중추 10개)
| 파일 | 역할 | 태그 |
|---|---|---|
| `engine/observe/scanner/binance_live_client.py` | 공개 REST: klines/funding/OI/LSR/depth/taker | ⚠️ mainnet 경계 SSOT(무인증 GET) |
| `engine/observe/scanner/market_data.py` | LiveMarketDataClient — 통합 MarketSnapshot(forming-drop) | provenance 뿌리 |
| `engine/observe/scanner/binance_ws_client.py` | WS markPrice/aggTrade/kline (default-OFF CVD) | |
| `engine/infra/ws/fast_path_runner.py` | WS 저지연 fast-path 러너 | [걸침 06_reactive — 거주=infra] |
| `engine/observe/analysis/indicators.py` | EMA/RSI/ADX/ATR/BB/Stoch/Supertrend | |
| `engine/observe/analysis/liquidation_map.py` | 청산 heatmap (heuristic 사후 + forward map 재작성 대상) | |
| `engine/observe/analysis/positioning.py` | LSR/OI + MAD-z divergence | |
| `engine/observe/analysis/orderbook.py` | 오더북 OBI/depth | |
| `engine/observe/analysis/cvd_imbalance.py` | CVD 불균형 (spot/perp) | |
| `engine/microstructure_signal.py` | fetch_all: OBI/TFI/funding/LSR dict (공개 GET) | [걸침 market_context 소비] |

## 6. 개편 방향
- **structure 신규 작성 비중 큼**(기존 flow 대응 폴더 빈약 — scanner/market_context distill만 존재, 심볼 상태벡터 통합 구조도 부재였음).
- **provenance 토대**(scanner 감사 backlog T1~T5): 소스별 freshness 거버넌스(`compute_staleness_meta` 전 소스 확장) · 경량 provenance field(source/as_of/age) · MAD ingest outlier 가드 · candle timestamp-continuity · WS 재연결 backfill. record-only=Stage1, enforce=Stage2.
- **WS 인프라 게이트**: spot-perp CVD split·OFI·microprice·liq forward map은 WS book/trade 스트림 필요(`binance_ws_client` 존재하나 default-OFF). `USE_WEBSOCKET_CVD=1` 활성화 *전* forming-drop + aggTrade dedup 선결(그 시점 S0 승격).
- **market_context 유동성 연속화**: Amihud illiquidity(M-1 완료, record-only) → forward percentile로 정적 tier 연속화(enforce=M-4, order-path codex).
- shim 정리: `execute/execution`·`decide/signal` 하위 11줄 wrapper shim은 타깃 컴포넌트로 재귀속·삭제 후보.

## 7. 연결
- 상류: 외부 세계(Binance/Deribit/yfinance 공개 GET/WS)
- 하류: 01_observe_market(레짐·phase 계산) · 03_levels(캔들·ATR) · 05_scenario · 06_reactive(WS 틱) · 07_entry(gate 입력) · 08_risk(micro_score cap)
- **latent_coupling 주의(PRINCIPLES §3-J)**: ①`fast_path_runner.py`가 `infra/ws/`에 거주하나 소비=06_reactive 저지연 진입 → 소유 경계 미확정 시 데이터 관측(02)과 반응형 진입(06)의 책임이 한 파일에 얽힘. ②`microstructure_signal.py`가 engine 루트 거주하며 market_context가 소비 → 02 관측 producer vs market_context scorer 이중카운트(producer가 이미 OBI+TFI confluence 가산 후 scorer가 재boost, score-clamp 보호). ③WS-CVD forming leak(dormant)는 default-OFF라 현재 무해하나 toggle ON 시 lookahead=S0 승격 — 활성화 PR에서 forming-drop+dedup 선결 강제. ④`us_market_client/news_feed/universe_builder`가 이 폴더(scanner)에 물리 거주하나 소유=01_observe_market — 미래 이동 시 import 파장.
