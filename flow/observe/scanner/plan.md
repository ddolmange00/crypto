# flow/observe/scanner — 데이터 수집/provenance 엔진 계획

> 코드 = `engine/observe/scanner/` · **이 파일 = 계획→완료보고서** · 자료조사·감사 = [research.md](research.md) · 인덱스 [flow/README](../../README.md).
> 계층: Observe(데이터 진입점) · 전역 phase: [[PHASE_STATUS]] · 미러 스윕 #3.

## 1. 목적
외부 세계(Binance 공개 REST/WS·Deribit·yfinance·뉴스·이벤트)를 봇이 소비할 **MarketSnapshot**으로 수집·정규화한다.
모든 하류(observe/decide/risk)의 데이터 진입점 = **provenance 의 뿌리**. 안전 핵심 = mainnet 공개 GET 경계(서명·주문 금지).

## 2. 구조 (모듈 맵 — 21파일)
| 군 | 모듈 | 역할 |
|---|---|---|
| **Binance 코어** | `binance_live_client`(공개 REST: klines/funding/OI/LSR/depth/taker) · `binance_ws_client`(WS markPrice/aggTrade/kline) · `market_data`(LiveMarketDataClient — 통합 MarketSnapshot, forming-drop) · `taker_flow_client` · `cvd_accumulator` · `universe_builder`(24h vol + extreme funding 필터) | 가격·지표 수집 SSOT |
| **대체 데이터** | `deribit_skew_client`(옵션 skew·maxpain) · `us_market_client`(yfinance NDX/SPX/VIX/DXY/10Y) · `cross_exchange`(김프) · `basis_monitor` · `stablecoin_monitor`(depeg→kill) · `coingecko_client` · `fear_greed_client` | 직교 맥락 |
| **뉴스·이벤트** | `social_monitor_client` · `news_feed`(수집) · `news_force_refresh`(트리거) · `news_classifier`(예정 SSOT·미배선) · `event_calendar_client`(FOMC/FRED) · `earnings_calendar_client` · `exchange_incident_monitor` | 이벤트/심리 |

## 3. 감사 결과 (2026-06-22 — researcher ×3 + 웹 SOTA, 상세 [research.md](research.md))
**전체 S0 = 0.** mainnet 경계 clean(무인증 공개 GET/WS only, 서명·주문 경로 0건). backtest 는 lookahead-safe wrapper(us_indices_loader). forming-drop 기본 ON. kill 트리거는 fail-closed 방향.
발견: social 미래-timestamp lookahead(→수정 F1/F3)·_parse_iso naive(→F2)·WS-CVD forming leak(dormant)·stablecoin 단일틱 영구kill(review_priority)·cross_exchange 무캐시·classifier SSOT 미배선·incident 공지경로 dead.

## 4. 보완 + 설계 backlog
**✅ 적용(2026-06-22) — lookahead/crash 위생(observe-safe)**:
- **F1** `social_monitor_client:137` 미래 timestamp 제외(`0 <= age <= ttl`) — social=과거shock이라 미래=bad-data, lookahead 차단. event_hierarchy(macro 사전이벤트 load-bearing)와 무관.
- **F2** `social_monitor_client._parse_iso:420` RFC2822 무offset → aware 강제(naive 빼기 TypeError 차단).
- **F3** `daily_bias_report:201` social TTL 에 미래 제외(`age<0 or age>max`) 추가(A3 fail-closed 에 이어).

**설계 backlog (Stage 1 observe-safe 토대 — 묶음 슬라이스 권장)**: T1 소스별 freshness 거버넌스 · T2 경량 provenance field · T3 MAD ingest outlier 가드 · T4 candle timestamp-continuity · T5 WS 재연결 backfill. 전부 `market_data.get_snapshot`/공용 SSOT → record-only 토대는 Stage1, enforce 는 Stage2. 기존 helper 재사용(MAD=positioning, staleness=compute_staleness_meta, interval=_INTERVAL_MINUTES, range-fetch=get_klines_range).

**review_priority / 설계결정 (별도 처리)**:
- **stablecoin 단일틱→영구 all_block**: confirmation gate(N틱/2소스) + auto-reset — kill_switch 경로라 Codex/safety + 대표님. (현재 fail-closed=안전측이라 즉시차단 아님, 운영가용성.)
- **WS-CVD forming-drop + aggTrade dedup**: `USE_WEBSOCKET_CVD=1` 활성화 *전* 선결(그 시점 S0 승격). 토글 ON PR 과 묶음.
- **incident 공지경로 배선**(bot_app/loops.py:1391 auto_trigger에 news headline 전달) or 명시 제거 — kill_switch 경로.
- **news_classifier SSOT 배선**: news 재설계 트랙(direction 키워드셋 중복 단일화).

## 5. 완료사항
| 항목 | 일자 | 검증 | 커밋 |
|---|---|---|---|
| 미러 스윕 #3 감사(21파일 4-에이전트) + SOTA + flow 문서 | 06-22 | S0=0, mainnet 경계 grep clean | (이 커밋) |
| F1/F2/F3 lookahead·crash 위생(social 미래제외·aware 파싱) | 06-22 | 5592 PASS(+6 _parse_iso 단위), **자급검증**(Codex 다운 §research) | (이 커밋) |

## 6. 완료보고서 (2026-06-22)
**목적**: 데이터 진입점 21파일의 mainnet 경계·lookahead·무결성 정밀 감사 후 위생 보완.
**결과**: S0=0(공개 GET 경계 확인). social 신선도 경로의 **미래-timestamp lookahead-class 버그 2곳 + naive-datetime crash 1건** 수정(F1/F2/F3) — 전부 observe(daily_bias 소프트 prior). 정상 fresh 이벤트 오드랍 없음(미래=clock오차/bad-data만 제외).
**안전**: macro 사전-이벤트(event_hierarchy 미래=active load-bearing)는 건드리지 않음 — social 전용 freshness 만 보정. 진입/주문/사이징 무관.
**검증**: 5592 PASS(+6 단위), **자급검증**(Codex 프로세스 사망 — observe S2/S3라 S0위험 없음, 모델-독립 아님) = [research.md](research.md).
**잔여**: review_priority(stablecoin kill 가드·incident 배선)·dormant(WS-CVD)·news트랙(classifier SSOT)·Stage1 토대(T1~T5 freshness/provenance) — §4 backlog. 봇ON 데이터·order-path 게이트 후속.
