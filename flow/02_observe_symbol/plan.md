---
type: design
status: active
updated: 2026-07-05
component: observe_symbol
tags: [crypto, observe, symbol, plan]
---

# 02_observe_symbol — 작업 계획

> `structure.md` = 최종 형태 권위. 이 파일 = 거기 도달하는 작업 계획(날짜 누적).

## 개편 슬라이스
1. **심볼 상태벡터 통합 구조도**(신규) — 흩어진 수집(scanner)·지표(indicators)·미시구조(orderbook/cvd/microstructure)·맥락(market_context)을 단일 MarketSnapshot record 계약으로 명시(기존 flow 대응 빈약).
2. **provenance 토대**(scanner T1~T5) — 소스별 freshness·경량 provenance field·MAD ingest 가드·candle timestamp-continuity·WS 재연결 backfill. record-only=Stage1.
3. **WS 인프라 게이트** — spot-perp CVD split·OFI·microprice·liq forward map(WS 필요). forming-drop + aggTrade dedup 선결.
4. **market_context 유동성 연속화** — Amihud illiquidity(M-1 완료) → forward percentile로 정적 tier 연속화(enforce=order-path codex).

## 흡수 이력 (구 flow distill — 2026-07-04 재편)

### scanner (observe/scanner/plan+research 흡수 — 2026-06-22 미러 스윕 #3)
- 감사 **전체 S0=0.** mainnet 경계 clean(21파일 무인증 공개 GET/WS, `signature|hmac|api_key|/order|/account` grep 0건). forming-drop 기본 ON. kill 트리거 fail-closed.
- **F1/F2/F3 수정**(lookahead/crash 위생): social 미래-timestamp 제외(`social_monitor_client:137`·`daily_bias:201`, `0<=age<=ttl`) + `_parse_iso` RFC2822 aware 강제(naive TypeError 차단). 전부 observe(daily_bias 소프트 prior). ⚠️ macro 사전-이벤트(event_hierarchy 미래=load-bearing)는 건드리지 않음 — social 전용만.
- **설계 backlog(Stage1 observe-safe 토대)**: T1 소스별 freshness 거버넌스(`compute_staleness_meta` 전 소스 확장) · T2 경량 provenance field(source/as_of/age) · T3 MAD ingest outlier 가드(modified-z 3.5) · T4 candle timestamp-continuity · T5 WS 재연결 backfill(`get_klines_range` 존재). record-only=Stage1, enforce=Stage2.
- **review_priority(별도 처리)**: stablecoin 단일틱→영구 all_block(confirmation gate + auto-reset, kill_switch 경로) · WS-CVD forming-drop + aggTrade dedup(`USE_WEBSOCKET_CVD=1` 활성화 전 선결, S0 승격) · incident 공지경로 배선(kill_switch) · news_classifier SSOT 배선(news 재설계 트랙).
- SOTA TIER2: 자체 GEX(Deribit 무키)·diff-depth 1000-level 로컬북·멀티-venue OI·Hyperliquid 공개 WS(데이터소스로만). 기각: 유료벤더(CoinGlass/Amberdata)·엔터프라이즈 lineage(dataclass로 충분)·ccxt/python-binance(urllib 충분).

### market_context (observe/market_context/plan+research 흡수 — 2026-06-21 미러 스윕 #2)
- 감사 **S0/S1=0.** micro_score→risk/gate fail-safe(차단 방향), sizing/leverage 직접 미유입, lookahead 없음, tier 단일 SSOT.
- 발견: funding dead-store(`micro_score.py:104-110`, config funding_weight 무영향 silent no-op) · tier_risk_multiplier dead(`tier.py:41`, IMP-085 미배선) · OBI/TFI 이중카운트(producer+scorer, score-clamp 보호) · neutral-net boost(uncertain).
- **M-1 ✅ Amihud illiquidity observe metric**: `tier.py compute_amihud_illiquidity`(순수, mean(|ret|/dollar_vol), fail-soft None, window=14 문헌prior). `engine_profile ctx["amihud_illiq"]` **record-only** emit(classify_symbol_tier 불변). Codex xhigh S0/S1/S2=0.
- backlog: M-2 funding dead-store(wire vs remove — 대표님 결정) · M-3 sector_strength 배선 확인 · M-4 tier 연속화(forward percentile, codex_required) · M-5 manipulation 가드(depth-collapse+spread-spike, 임계근거 0-A).
- SOTA: Amihud illiquidity(Brauneis JBF 2021, REAL — 리스크/sizing 입력만, 방향예측 금지) · square-root impact sizing(Bouchaud √-law, `slippage_model` OFF → 활성화) · micro-cap manipulation 가드(arxiv 2504.15790). 기각: Talos sigmoid 4bp(벤더)·Amihud premium 수익신호(크립토 약)·CoinGecko narrative.

## backlog / 다음
- provenance 토대 T1~T5 = 묶음 슬라이스 권장(전부 `market_data.get_snapshot`/공용 SSOT record-only).
- WS-CVD 활성화 = forming-drop + dedup 선결 후 toggle PR과 묶음(S0 승격 주의).
- M-2/M-4/M-5 = order-path/risk = codex_required + 봇ON 데이터. 성능검증(IC/PF) = 제일 마지막.

## 최종 아키텍처 정렬 (2026-07-05 전면 감사 — SYSTEM_FLOW_MAP Part B~D)

- **판정: 유지.** WS 재연결·mainnet 경계 clean 재확인. 기존 4슬라이스 유효.
- **배정: P5-2 rate governor(F6, 신규)** — `binance_live_client.py:683` `_get` 이 429 를 URLError 와 동일 삼킴(backoff·Retry-After·weight budget 부재), 4워커 공유 governor 없음 → 심볼 10+ 확장의 전제조건. provenance T1(freshness 거버넌스)과 자연 결합 슬라이스.
- **P2 probe(외부합의 대조)**: 멀티-TF 상위캔들 1-shift(완성캔들 close 기준) 존재 여부 실측 — lookahead 표준 처방 대조. 02 데이터 조립 소관.
- **모델 티어**: rate governor 구현 = Opus(+2-lens) · probe = Opus.
