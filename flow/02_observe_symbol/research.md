---
type: research
status: active
updated: 2026-07-04
component: observe_symbol
tags: [crypto, observe, symbol, research]
---

# 02_observe_symbol — 자료조사·근거

> 심볼 데이터 수집·지표·미시구조 관측의 설계 근거. 실코드·문헌·감사 findings 누적.

## mainnet 경계 판정 (안전 최우선 — 불가침)
- 21 수집파일 전부 **무인증 공개 GET/WS**(klines·premiumIndex·openInterest·depth·trades·ticker·fundingRate·LSR·taker + wss markPrice/aggTrade/kline + Deribit/yfinance/CoinGecko/F&G/FRED). grep(`signature|hmac|api_key|/order|/account|X-MBX-APIKEY`) = Binance 주문/계좌/서명 **0건**. CLAUDE.md §2 허용 경계 내 — 누수 없음.
- forming-drop 기본 ON → 모든 지표/CVD 입력 closed-only(lookahead 구조적 차단).

## lookahead·crash 위생 (scanner F1/F2/F3 — 2026-06-22)
- ⭐ social 미래 timestamp=fresh 통과(`social_monitor_client:137` + `daily_bias:201`) = lookahead-class → 미래 제외(`0<=age<=ttl`). social=과거 shock이라 미래=clock오차/bad-data. ⚠️ event_hierarchy(macro 사전이벤트 미래=active load-bearing)는 건드리지 않음.
- `_parse_iso` naive 반환(RFC2822 무offset) → aware now 빼기 TypeError → aware 강제(F2).
- WS-CVD forming-bucket leak + aggTrade dedup 부재 = **dormant**(`use_websocket_cvd=False`) → **toggle ON 시 S0 승격**(선결조건).

## provenance SOTA (트래커 "provenance" 직격 — record-only 토대=Stage1 가능)
- **T1 소스별 freshness 거버넌스**: `compute_staleness_meta`(binance_live_client)를 전 소스(OI/LSR/funding/basis/skew/maxpain)로 확장 → `*_age_sec`/`*_is_stale` 부착, 하류 stale down-weight. 출처 OvalEdge/Seemore lineage 2025.
- **T2 경량 provenance**: 각 신호 `(source, as_of, age)` 메타(dataclass field, 무거운 lineage 플랫폼 불요).
- **T3 분포기반 ingest outlier 가드**: modified-z `0.6745·(x−med)/MAD`, |z|>3.5 + local window. 기존 `positioning.divergence_zscore`(MAD) 재사용. 출처 Medium z-score/MDPI.
- **T4 candle timestamp-continuity**: 인접봉 간격=`_INTERVAL_MINUTES` 검증, gap 로깅/backfill(network-free 단위테스트 가능).
- **T5 WS 재연결 backfill**: 마지막 ts 이후 REST backfill(`get_klines_range` 존재). 현 backoff는 재연결만, 구간손실 복구 없음.
- TIER2: 자체 GEX(Deribit `get_book_summary_by_currency` 무키)·diff-depth 1000-level 로컬북(현 20-level)·멀티-venue OI(Bybit/OKX 공개)·Hyperliquid 공개 WS(데이터소스로만).
- 기각: 유료벤더(CoinGlass/Amberdata/CoinAPI — 공개 Deribit/Binance 자체산출 가능)·엔터프라이즈 lineage(과설계)·ccxt/python-binance(vetting gate, urllib 충분).
- 출처: [CoinAPI 2025] · [Kaiko pricing] · [Binance local order book docs] · [Deribit get_book_summary] · [Hyperliquid WS] · [Modified z-score MAD].

## 미시구조·유동성 SOTA (market_context — 심볼 체급/유동성 맥락)
- ⭐ **Amihud illiquidity (ILLIQ = |daily return|/dollar volume)** — 정적 명단 tier를 *측정된 유동성*으로 보강. 출처 Brauneis et al. JBF 2021. **REAL**(단 illiquidity-*premium* 수익예측은 크립토 약함 → 리스크/sizing 입력만, 방향예측 금지). M-1 구현 완료(record-only, mean(|ret|/dollar_vol), fail-soft None).
- **Square-root market-impact sizing** (impact ∝ √(Q/V)) — 저유동 심볼 사이즈 √법칙 축소. 출처 Bouchaud √-law(arxiv 1811.05230). `slippage_model.walk_slippage_bps`/`estimate_max_qty_within_bps` 존재하나 `CRYPTO_SLIPPAGE_WALK_ENABLED=0`(OFF) → 검증 후 활성화. order-path/risk=codex_required(S1), 마지막.
- **micro-cap manipulation 가드** (volume-spike + depth-collapse + spread-spike 동시) — 출처 arxiv 2504.15790. **REAL 시그니처**. alt_gate squeeze 일부 중복 → 진짜 additive 조합(depth-collapse+spread-spike)만 배선.
- 기각: Talos sigmoid 4bp(벤더)·Amihud premium 수익신호(크립토 약·horizon 불일치)·CoinGecko narrative "+2940%"(survivorship)·외부 manipulation 벤더(내부 자급 가능).
- 출처: [Brauneis JBF 2021] · [Amihud 2002] · [Bouchaud √-law] · [Pump-Dump microstructure arxiv 2504.15790].

## market_context 감사 findings (2026-06-21 — S0/S1=0)
- micro_score→risk/gate 경로 fail-safe: `check_micro_hard_block`은 신호 차단(보수적)뿐, 실거래누수/킬스위치우회/과대 size 통과 아님. micro_score delta는 confluence.score(0-100 클램프)로만 흘러 risk_pct/qty/leverage 직접 미유입(grep 확인).
- [S2] funding dead-store(`micro_score.py:104-110` `_=funding_str*cfg.funding_weight` 폐기 → config 무영향 silent no-op) — 해소=wire(behavior 변경) vs remove(설계 결정) defer.
- [S2] tier_risk_multiplier dead(`tier.py:41`, 소비자 0, IMP-085 미배선) — slippage_model `tier_multiplier`와 별개.
- [S3] OBI/TFI 이중카운트(producer가 이미 confluence 가산 후 scorer 재boost, score-clamp 폭주 불가).
- tier 단일 SSOT: `classify_symbol_tier`(tier.py) — 소비자(risk_engine·threshold_resolver·tier_policy_resolver·persona) 전부 동일 호출(정책적용이지 재분류 아님).

## 미해결·후속
- provenance T1~T5 = 묶음 슬라이스(전부 record-only Stage1).
- WS-CVD 활성화 = forming-drop + aggTrade dedup 선결(S0 승격).
- M-2/M-4/M-5 = order-path/risk codex_required + 봇ON 데이터.
- 검증 한계: 2026-06-22 F1/F2/F3은 Codex 다운으로 자급검증(모델-독립 아님). observe S2/S3라 S0 위험 없음. M-1은 Codex xhigh 적대검증 완료(S0/S1/S2=0).
