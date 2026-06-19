---
type: reference
title: "시나리오·시장 레짐 (레짐분류·이벤트기반·상태머신) — GitHub 자료 수집"
topic: scenario_regime
collection: github-2026-06-14
updated: 2026-06-14
source: "GitHub WebSearch+WebFetch 수집·검증 (Claude 워크플로)"
tags: [research/github, topic/scenario_regime]
---

# 시나리오·시장 레짐 (레짐분류·이벤트기반·상태머신) — GitHub 핫 자료

> **요약**: 우리는 이 주제의 핵심 골격(명시적 시나리오 상태머신 scenario_queue.py, regime side gate, macro_regime_provider, WS 이벤트 디스패처, walk-forward OOS validator, LLM 주장을 결정론 지표로 검증하는 trend_reversal, action_executor clamp/guard chain)을 이미 손으로 구현해 보유한다. 따라서 통째 도입(nautilus/basana/aat/transitions/HMM 프레임워크)은 모두 이중구현·과적합·실거래 인프라 리스크로 reject 또는 패턴 차용 한정이다. 진짜 훔칠 가치는 두 곳에 집중된다 — (1) QuantStart/HMM 레퍼런스의 '레짐은 진입만 막고 청산은 항상 허용 + pickle 추론전용 + OOS 분리'를 우리 §16-5 DEMOTE(hard→soft) 방향게이트와 학습루프 lookahead 게이트의 정통 근거로 인용, (2) qrak/LLM_trader의 'LLM 자기평가를 결정론 지표로 반증(falsification)' + Reflection Engine(N거래마다 규칙 합성) + ChromaDB 거래경험 메모리는 우리 conviction AUC≈0.49(변별력 없음) 문제와 self_evolution/mistake_ledger 학습루프를 정직화할 직접 설계 청사진이다.

## ⭐ 먼저 볼 것
- **qrak/LLM_trader** — 'LLM 자기평가를 결정론 지표로 반증(falsification)·대체' + Reflection Engine(N거래마다 규칙 합성)이 우리 conviction AUC≈0.49 변별력 문제와 self_evolution/mistake_ledger 정직화의 직접 청사진.
- **QuantStart — Market Regime Detection using HMM (RegimeHMMRiskManager)** — '레짐은 진입만 막고 청산은 항상 허용 + pickle 추론전용 + OOS 분리'가 우리 §16-5 DEMOTE(hard→soft) 방향게이트와 학습루프 lookahead 게이트의 정통 레퍼런스.
- **AsyncAlgoTrading/aat** — 이벤트를 '명사(데이터)/동사(주문)'로 가르는 콜백 분류가 우리 시나리오 생각↔주문 단절(observe라 주문 못 막음) 문제를 구조적으로 푸는 모델.
- **pytransitions/transitions** — 명시적 FSM(상태=시나리오 단계, 조건부 전이=게이트, queued=force_refresh 직렬화)으로 손구현 scenario_queue를 정형화하면 상태전이 누락/이중발화를 구조적으로 차단.

## 📦 자료 목록

### 1. [QuantStart — Market Regime Detection using HMM (RegimeHMMRiskManager)](https://www.quantstart.com/articles/market-regime-detection-using-hidden-markov-models-in-qstrader/) — unknown ✅
- **분류**: article
- **한줄**: hmmlearn 2-state Gaussian HMM(저변동/고변동)을 학습한 뒤, 별도 전략의 진입을 레짐으로 '게이트'하는 RiskManager 패턴(고변동 레짐에서 신규 롱 차단, 청산은 허용)을 코드로 보여주는 정석 레퍼런스.
- **핵심 기법**: hmmlearn Gaussian HMM(2 components, full covariance), EM(Baum-Welch) 1000 iter 학습 후 pickle 직렬화로 추론 전용 배포, regime을 신규진입 차단 필터로만 사용(exit은 항상 허용), out-of-sample 분리(1993~2004 학습 / 2005~2014 백테)로 lookahead 회피, MA crossover 전략에 얹어 MDD 56%→24% 감소 실증
- **우리 프로젝트**: **부분보유** → `engine/execute/execution/regime_side_gate.py, engine/macro_regime_provider.py, engine/observe/regime/regime_policy.py, scripts/walk_forward.py`
  - 우리는 regime_side_gate(방향 품질 게이트)·macro_regime_provider(SSOT)·walk_forward.py(IMP-031 OOS 분리) 보유 — 단 '레짐은 진입만 막고 청산은 항상 허용'은 regime_side_gate가 entry-side만 다루므로 명시 인용 가치 있고, HMM(hmmlearn) 확률적 레짐탐지 자체는 grep 결과 우리 코드 부재(prompt/json 참고용만) · 우리 봇의 regime_side_gate / macro_regime_provider / apply_regime_direction_policy(bear→block_long)와 1:1로 대응하는 검증된 패턴. 특히 '레짐은 진입만 막고 청산은 허용'은 우리가 §16-5 DEMOTE(hard→soft)로 고민하던 방향게이트 설계의 정통 레퍼런스이고, pickle 추론전용+OOS 분리는 학습루프 lookahead 회피(0-A/S0 게이트)에 직접 인용 가능.

### 2. [akash-kumar5/CryptoMarket_Regime_Classifier](https://github.com/akash-kumar5/CryptoMarket_Regime_Classifier) — ~40 ✅
- **분류**: framework
- **한줄**: 크립토 멀티타임프레임 OHLCV로 6개 레짐(Strong/Weak Trend, Range, Choppy HighVol, Vol Spike, Squeeze)을 HMM→LSTM 2단으로 분류하고 position sizing/risk에 쓰도록 모델까지 export하는 파이썬 파이프라인.
- **핵심 기법**: momentum/volatility/trend 피처 + PCA 차원축소, HMM 비지도 레짐 라벨링 → 그 라벨로 LSTM 시계열 예측 학습(2-stage), 5m+15m 멀티타임프레임 결합, Keras Tuner 하이퍼파라미터 튜닝, trained models/scalers export로 downstream(전략선택·사이징) 플러그인
- **우리 프로젝트**: **부분보유** → `engine/observe/regime/regime_classifier.py, engine/observe/regime/regime_cell.py, engine/observe/analysis/vol_state.py`
  - 우리 regime_classifier(trend×vol×funding×OI→verdict 합성)·regime_cell·vol_state 가 결정론 다요인 레짐분류 보유 — 6-레짐 라벨(Squeeze/Choppy HighVol)은 우리 up_chop/mid_rvol 출혈버킷(메모리 project_regime_observe) 정교화 후보지만, HMM→LSTM 2단 지도학습은 lookahead·과적합 위험으로 Codex/quant 감사 전제 시 검토 · 우리 engine/observe/regime/* 와 regime_classifier(trend×vol×funding×OI→verdict 합성)에 가장 근접한 크립토 전용 사례. 6-레짐 분류 체계와 'Squeeze/Choppy HighVol' 같은 라벨은 우리 up_chop/mid_rvol 출혈버킷 분류를 정교화할 후보이고, HMM 라벨→지도학습 2단 구조는 우리 conviction/eligibility_map 정직화에 참고 가능. 단 LSTM 도입은 lookahead·과적합 위험 커서 Codex/quant 감사 전제.

### 3. [kjpou1/regimetry](https://github.com/kjpou1/regimetry) — ~14 ✅
- **분류**: framework
- **한줄**: Transformer 인코더 임베딩 + 스펙트럴 클러스터링으로 라벨 없이 시계열 레짐(추세·반전·변동성 전환)을 비지도 발견하고 Markov transition으로 구조를 해석하는 활발한(131커밋) 연구 프레임워크.
- **핵심 기법**: rolling window(기본 30봉)를 positional-encoding Transformer encoder로 임베딩, spectral clustering + Hungarian algorithm으로 run간 라벨 정합, Markov transition matrix로 레짐 전이구조 분석, t-SNE/UMAP 임베딩 시각화, ingest→embed→cluster→interpret CLI 파이프라인
- **우리 프로젝트**: **검토필요** → `engine/observe/analysis/zone_scenario.py, scripts/analyze_macro_regime_transitions.py`
  - 우리 zone_scenario·analyze_macro_regime_transitions(전이 cohort) 보유하나 '클러스터=상태' 비지도 발견(Transformer+spectral)은 부재 — 'detection lag(마지막 29봉은 미래 레짐변화 미반영)' lookahead 경계 명시는 우리 observe 계측에 인용 가치 있으나 Transformer 도입은 즉용 보류 · 우리가 zone_scenario/시나리오 상태를 '클러스터=상태'로 정의할 때 참고할 비지도 접근. 특히 '마지막 29봉은 미래 레짐변화를 반영 못 한다'는 detection lag 명시는 우리 observe 계측의 lookahead 경계 설정에 그대로 인용 가능. Markov transition 해석은 macro_regime 히스테리시스(dwell/whipsaw) 설계 근거로 쓸만함.

### 4. [0x596173736972/MarketRegimeTrader](https://github.com/0x596173736972/MarketRegimeTrader) — ~13 ✅
- **분류**: framework
- **한줄**: HMM 레짐탐지 + Topological Data Analysis(TDA, persistent homology) + walk-forward validation으로 레짐별 적응전략(모멘텀/평균회귀/변동성/역추세)을 자동생성·백테하는 Streamlit 플랫폼.
- **핵심 기법**: hmmlearn HMM + EM으로 레짐 추정, persistent homology(TDA)로 시장구조 복잡도/persistence score 산출, rolling-window walk-forward + per-window 파라미터 최적화 + 안정성 평가로 과적합 탐지, VaR/CVaR/Sharpe/Sortino/Calmar/MDD/stress test 리스크 스위트, 레짐별 전략 자동생성(momentum/mean-reversion/adaptive-vol/contrarian)
- **우리 프로젝트**: **부분보유** → `scripts/walk_forward.py, engine/infra/backtest/param_optimizer.py, engine/learn/ai_native/self_evolution.py`
  - walk_forward.py(OOS)·param_optimizer 보유 — per-window 파라미터 안정성 평가(과적합 탐지)는 self_evolution/engine_params 정직화에 방법론 차용 가치. TDA(persistent homology)는 novelty·검증부담으로 보류 · 별은 적지만(13) walk-forward+per-window 파라미터 안정성 평가는 우리 self_evolution/engine_params 과적합 방지에 직접 쓸 방법론이고, 레짐별 전략스위칭 카탈로그는 우리 '단원(regime)→유형(엔진)' 매칭 아키텍처와 동형. TDA는 novelty라 즉용은 보류(검증부담), 방법론 차용 위주.

### 5. [Sakeeb91/market-regime-detection](https://github.com/Sakeeb91/market-regime-detection) — ~10 ✅
- **분류**: paper-impl
- **한줄**: HMM(Gaussian emissions)+GMM 대안 + change-point detection으로 3레짐(Bull/Calm, Bear/Crisis, Transition)을 잡고, 명시적으로 'walk-forward, no lookahead bias'를 표방하는 교육용 레짐탐지 모듈.
- **핵심 기법**: Gaussian-emission HMM + GMM 클러스터링 대안 경로, change point detection으로 구조적 단절 탐지, returns/volatility/TA 피처 엔지니어링, walk-forward validation(lookahead 없음 명시), regime-conditioned 적응전략
- **우리 프로젝트**: **부분보유** → `scripts/walk_forward.py, engine/macro_regime_provider.py (CRYPTO_MACRO_REGIME_HYSTERESIS), engine/infra/state/regime_state.py`
  - 우리 macro_regime 히스테리시스(dwell/RegimeStateStore)·walk_forward 보유 — change-point detection으로 '경계진동 vs 진짜 전환' 구분하는 접근과 Transition을 별도 상태로 두는 설계는 우리 whipsaw 보류(dwell) 로직 보강 아이디어로 차용 가치 · 코드량은 적으나(1커밋) change-point detection + 명시적 no-lookahead walk-forward는 우리 macro_regime 히스테리시스(경계진동 vs 진짜 전환 구분)와 학습루프 lookahead 게이트에 참고가치. Transition 레짐을 별도 상태로 두는 설계는 우리 whipsaw 보류(dwell) 로직 보강 아이디어.

### 6. [nautechsystems/nautilus_trader](https://github.com/nautechsystems/nautilus_trader) — ~23.5k ✅
- **분류**: framework
- **한줄**: Rust 코어 + Python의 '결정론적 이벤트기반' 프로덕션 트레이딩 엔진. 연구↔백테↔라이브를 동일 전략코드로 돌리고, message bus + cache + 옵션 Redis 영속으로 상태를 관리(23.5k★, 2026-06 활발).
- **핵심 기법**: deterministic event-driven architecture(quote/trade/bar/orderbook tick, nanosecond), message bus 기반 이벤트 전파 + cache/Redis 상태영속, 동일 전략코드 backtest↔live(unified time/execution semantics)로 sim-real drift 제거, 20+ 거래소 어댑터(Binance/Bybit/Deribit 등) 모듈 구조, multi-venue/multi-instrument 백테 엔진
- **우리 프로젝트**: **부분보유** → `engine/infra/ws/event_dispatcher.py, engine/infra/ws/binance_ws_client.py, engine/execute/execution/binance_virtual.py`
  - 우리 WS event_dispatcher(tier 분류+백프레셔 asyncio.Queue)·binance_virtual 어댑터 보유 — '연구=라이브 동일코드'·message bus 패턴은 메모리 '파이프라인 3단계 모듈화' 재설계 참고가치이나, 23.5k★ 통째 도입은 이중구현으로 reject(패턴 차용만) · 우리 bot.py 단일 스캔루프 → 이벤트기반 재설계(메모리의 '파이프라인 3단계 모듈화')에 최상위 레퍼런스 아키텍처. message bus/cache 분리, '연구=라이브 동일코드'(우리 백테↔테스트넷 venue 분리 고민)와 nanosecond 결정성은 시나리오 fire/scenario_queue 재설계 시 구조 표준으로 인용 가능. 단 통째 도입은 reject(이중구현)—패턴 차용만.

### 7. [gbeced/basana](https://github.com/gbeced/basana) — ~841 ✅
- **분류**: framework
- **한줄**: 크립토 중심의 Python async·이벤트기반 알고트레이딩 프레임워크. 가격/오더북 이벤트를 asyncio로 비동기 처리, 시뮬레이션 거래소로 백테 후 Binance/Bitstamp 라이브(841★, 2025-12 v1.10).
- **핵심 기법**: asyncio 비동기 이벤트 루프(non-blocking, 가격/오더북 이벤트 구독), WebSocket 로컬 오더북 동기화 + 주기적 REST 스냅샷 일관성 검증, 시뮬레이션 거래소로 동일코드 백테→라이브, Binance/Bitstamp 어댑터, 이벤트 콜백형 전략 정의
- **우리 프로젝트**: **부분보유** → `engine/execute/execution/binance_virtual.py, engine/execute/execution/external_close_accounting.py, engine/infra/ws/user_data_stream.py`
  - '로컬 오더북+주기 REST 스냅샷 일관성 검증'은 우리 reconcile_runtime/userTrades SSOT 정합(external_close_accounting ghost-drop 회계)과 동형으로 이미 보유 — Python 순정이라 이벤트기반 전환 시 binance_virtual 어댑터 구조 참고에 적합하나 통째 도입은 불필요 · Python 순정·크립토 전용이라 우리 코드베이스에 nautilus보다 이식 친화적. '로컬 오더북 + 주기 REST 스냅샷 일관성 검증'은 우리 reconcile_runtime/userTrades SSOT 정합검증(ghost-drop 회계)과 동형이고, 이벤트기반 전환 시 우리 binance_virtual 어댑터 구조 참고에 적합.

### 8. [AsyncAlgoTrading/aat](https://github.com/AsyncAlgoTrading/aat) — ~820 ✅
- **분류**: framework
- **한줄**: 비동기 이벤트기반 알고트레이딩 프레임워크(Python+C++). onTrade/onNoun(데이터)·onVerb(주문) 콜백 모델, 통합 risk/execution 엔진, 동일코드 백테(820★).
- **핵심 기법**: onNoun(데이터 이벤트)/onVerb(주문 이벤트) 분리 콜백 아키텍처, trading/risk/execution/backtest 4엔진 분리 + 통합 거래소 인터페이스, risk engine의 position/order limit 강제, limit-order book 구현(advanced flags), 동일 전략코드 라이브↔백테 슬리피지/수수료 모델링
- **우리 프로젝트**: **적용가능** → `engine/execute/execution/scenario_queue.py, engine/risk/risk/risk_engine.py`
  - 이벤트를 '명사(데이터)/동사(주문)'로 가르는 콜백 분류는 우리 시나리오 생각↔주문 단절(메모리 project_scenario_queue_audit: 생각은 observe라 주문 못 막음) 문제를 구조적으로 풀 새 모델 — risk_engine을 별도 강제 엔진으로 분리하는 패턴은 우리 게이트 배선 정합성 참고. 통째 도입X, 분류 모델만 차용 · 이벤트 타입을 '명사(데이터)/동사(주문)'로 가르는 콜백 분류는 우리 시나리오 생각↔주문 단절(메모리 scenario_queue 감사: observe라 주문 못 막음) 문제를 구조적으로 풀 모델. risk engine을 별도 엔진으로 분리·강제하는 패턴은 우리 risk_engine/kill_switch 게이트 배선 정합성 참고.

### 9. [pytransitions/transitions](https://github.com/pytransitions/transitions) — ~6.5k ✅
- **분류**: library
- **한줄**: 파이썬 객체지향 유한상태기계(FSM) 라이브러리. 계층/중첩 상태, 조건부 전이, before/after 콜백, 큐잉 전이, threadsafe(LockedMachine), 상태 pickle 영속까지(6.5k★, 활발).
- **핵심 기법**: hierarchical/nested state machine(복잡 워크플로 조직화), conditional transitions(conditions/unless) + before/after/internal/reflexive 전이, ordered & queued transition processing(이벤트 폭주 직렬화), LockedMachine threadsafe + 상태 pickling 영속, Mermaid/Graphviz 다이어그램 자동생성
- **우리 프로젝트**: **적용가능** → `engine/execute/execution/scenario_queue.py (손구현 상태머신 WATCH→APPROACH_CONFIRM→ENTER_1→ENTER_2→MANAGE/ABORT)`
  - scenario_queue.py가 사실상 명시적 FSM을 손으로 구현(상태상수+전이driver)하나 라이브러리 없는 ad-hoc — conditional transitions·queued processing(force_refresh 직렬화)·threadsafe LockedMachine·pickle 영속을 명시 FSM 라이브러리로 정형화하면 상태전이 누락/이중발화 구조적 차단. 단 의존성 추가는 신중(Codex 검토) · 우리 zone_scenario/scenario_fire가 사실상 암묵적 상태머신인데 모놀리식이라 버그원(메모리: 생각↔주문 단절·방향 비일관). 이 라이브러리의 명시적 FSM(상태=시나리오 단계, 조건부 전이=게이트, queued=force_refresh 직렬화)로 시나리오 엔진을 모듈화하면 상태전이 누락/이중발화를 구조적으로 차단 가능. threadsafe Lock은 우리 regime provider RLock+TTL과 정합.

### 10. [qrak/LLM_trader](https://github.com/qrak/LLM_trader) — ~68 ✅
- **분류**: framework
- **한줄**: LLM 크립토 트레이딩 프레임워크. 결정론적 지표/패턴으로 LLM 자기평가를 '반증(falsification)'하고, RSS 뉴스 RAG를 컨텍스트에 합성, ChromaDB로 거래경험·규칙·거부를 기억(memory-augmented)하는 구조(68★, 290커밋 활발).
- **핵심 기법**: falsification-based invalidation: LLM 추세주장 vs 계산된 ADX 교차검증, pattern_quality_scorer가 LLM 자기평가를 결정론값으로 대체, RSS(CoinDesk/CoinTelegraph/Decrypt/CryptoSlate) 뉴스 RAG → relevance scoring으로 컨텍스트 주입, ChromaDB 3컬렉션(거래경험/시맨틱규칙/시스템거부) + N거래마다 Reflection Engine이 best-practice/anti-pattern 규칙 합성, pre-execution guard chain(심볼 화이트리스트/최대사이징/쿨다운) + 슬리피지·거부 friction tracking, provider-agnostic(Gemini/OpenRouter/LM Studio fallback) + 멀티모달 차트이미지 입력
- **우리 프로젝트**: **부분보유** → `engine/learn/ai_native/action_executor.py (clamp/guard chain), engine/observe/analysis/trend_reversal.py (결정론 증거), engine/learn/review/confidence_calibration.py, engine/learn/review/mistake_ledger.py, engine/learn/ai_native/self_evolution.py`
  - 우리는 결정론 지표(trend_reversal)·LLM clamp/guard chain(action_executor sanitize/cooldown)·mistake_ledger(N거래 규칙 합성 유사)·response_log 작업기억 보유 — 단 'LLM 자기평가를 결정론 지표로 명시 반증(falsification)해 대체'는 우리 conviction AUC≈0.49(메모리 project_conviction_uninformative) 정직화 핵심 미보유 아이디어이고, ChromaDB 벡터 RAG 메모리(시맨틱 규칙/거부)는 grep 결과 부재(우리 history는 jsonl 최근N건뿐)→확장 여지 큼 · 우리 AI Native LLM 관리층(ollama/gemini 진입·포지션관리, news context 주입 CRYPTO_AINC_NEWS_CONTEXT, response_log 작업기억)과 가장 직접적으로 겹치는 사례. 특히 'LLM 자기평가를 결정론 지표로 반증·대체'는 우리가 conviction AUC≈0.49(변별력 없음) 문제를 푸는 핵심 아이디어이고, Reflection Engine(N거래마다 규칙 합성)은 우리 self_evolution/mistake_ledger 학습루프 설계 직접 참고. guard chain은 우리 sanitize_response/clamp와 동형(실거래 차단 경계 유지에 부합).

## 🔗 우리 프로젝트(CRYPTO_PROJECT) 매핑

| # | 자료 | 판정 | 우리 모듈 | 근거 |
|---|---|---|---|---|
| 1 | QuantStart — Market Regime Detection using HMM (RegimeHMMRiskManager) | 부분보유 | `engine/execute/execution/regime_side_gate.py, engine/macro_regime_provider.py, engine/observe/regime/regime_policy.py, scripts/walk_forward.py` | 우리는 regime_side_gate(방향 품질 게이트)·macro_regime_provider(SSOT)·walk_forward.py(IMP-031 OOS 분리) 보유 — 단 '레짐은 진입만 막고 청산은 항상 허용'은 regime_side_gate가 entry-side만 다루므로 명시 인용 가치 있고, HMM(hmmlearn) 확률적 레짐탐지 자체는 grep 결과 우리 코드 부재(prompt/json 참고용만) |
| 2 | akash-kumar5/CryptoMarket_Regime_Classifier | 부분보유 | `engine/observe/regime/regime_classifier.py, engine/observe/regime/regime_cell.py, engine/observe/analysis/vol_state.py` | 우리 regime_classifier(trend×vol×funding×OI→verdict 합성)·regime_cell·vol_state 가 결정론 다요인 레짐분류 보유 — 6-레짐 라벨(Squeeze/Choppy HighVol)은 우리 up_chop/mid_rvol 출혈버킷(메모리 project_regime_observe) 정교화 후보지만, HMM→LSTM 2단 지도학습은 lookahead·과적합 위험으로 Codex/quant 감사 전제 시 검토 |
| 3 | kjpou1/regimetry | 검토필요 | `engine/observe/analysis/zone_scenario.py, scripts/analyze_macro_regime_transitions.py` | 우리 zone_scenario·analyze_macro_regime_transitions(전이 cohort) 보유하나 '클러스터=상태' 비지도 발견(Transformer+spectral)은 부재 — 'detection lag(마지막 29봉은 미래 레짐변화 미반영)' lookahead 경계 명시는 우리 observe 계측에 인용 가치 있으나 Transformer 도입은 즉용 보류 |
| 4 | 0x596173736972/MarketRegimeTrader | 부분보유 | `scripts/walk_forward.py, engine/infra/backtest/param_optimizer.py, engine/learn/ai_native/self_evolution.py` | walk_forward.py(OOS)·param_optimizer 보유 — per-window 파라미터 안정성 평가(과적합 탐지)는 self_evolution/engine_params 정직화에 방법론 차용 가치. TDA(persistent homology)는 novelty·검증부담으로 보류 |
| 5 | Sakeeb91/market-regime-detection | 부분보유 | `scripts/walk_forward.py, engine/macro_regime_provider.py (CRYPTO_MACRO_REGIME_HYSTERESIS), engine/infra/state/regime_state.py` | 우리 macro_regime 히스테리시스(dwell/RegimeStateStore)·walk_forward 보유 — change-point detection으로 '경계진동 vs 진짜 전환' 구분하는 접근과 Transition을 별도 상태로 두는 설계는 우리 whipsaw 보류(dwell) 로직 보강 아이디어로 차용 가치 |
| 6 | nautechsystems/nautilus_trader | 부분보유 | `engine/infra/ws/event_dispatcher.py, engine/infra/ws/binance_ws_client.py, engine/execute/execution/binance_virtual.py` | 우리 WS event_dispatcher(tier 분류+백프레셔 asyncio.Queue)·binance_virtual 어댑터 보유 — '연구=라이브 동일코드'·message bus 패턴은 메모리 '파이프라인 3단계 모듈화' 재설계 참고가치이나, 23.5k★ 통째 도입은 이중구현으로 reject(패턴 차용만) |
| 7 | gbeced/basana | 부분보유 | `engine/execute/execution/binance_virtual.py, engine/execute/execution/external_close_accounting.py, engine/infra/ws/user_data_stream.py` | '로컬 오더북+주기 REST 스냅샷 일관성 검증'은 우리 reconcile_runtime/userTrades SSOT 정합(external_close_accounting ghost-drop 회계)과 동형으로 이미 보유 — Python 순정이라 이벤트기반 전환 시 binance_virtual 어댑터 구조 참고에 적합하나 통째 도입은 불필요 |
| 8 | AsyncAlgoTrading/aat | 적용가능 | `engine/execute/execution/scenario_queue.py, engine/risk/risk/risk_engine.py` | 이벤트를 '명사(데이터)/동사(주문)'로 가르는 콜백 분류는 우리 시나리오 생각↔주문 단절(메모리 project_scenario_queue_audit: 생각은 observe라 주문 못 막음) 문제를 구조적으로 풀 새 모델 — risk_engine을 별도 강제 엔진으로 분리하는 패턴은 우리 게이트 배선 정합성 참고. 통째 도입X, 분류 모델만 차용 |
| 9 | pytransitions/transitions | 적용가능 | `engine/execute/execution/scenario_queue.py (손구현 상태머신 WATCH→APPROACH_CONFIRM→ENTER_1→ENTER_2→MANAGE/ABORT)` | scenario_queue.py가 사실상 명시적 FSM을 손으로 구현(상태상수+전이driver)하나 라이브러리 없는 ad-hoc — conditional transitions·queued processing(force_refresh 직렬화)·threadsafe LockedMachine·pickle 영속을 명시 FSM 라이브러리로 정형화하면 상태전이 누락/이중발화 구조적 차단. 단 의존성 추가는 신중(Codex 검토) |
| 10 | qrak/LLM_trader | 부분보유 | `engine/learn/ai_native/action_executor.py (clamp/guard chain), engine/observe/analysis/trend_reversal.py (결정론 증거), engine/learn/review/confidence_calibration.py, engine/learn/review/mistake_ledger.py, engine/learn/ai_native/self_evolution.py` | 우리는 결정론 지표(trend_reversal)·LLM clamp/guard chain(action_executor sanitize/cooldown)·mistake_ledger(N거래 규칙 합성 유사)·response_log 작업기억 보유 — 단 'LLM 자기평가를 결정론 지표로 명시 반증(falsification)해 대체'는 우리 conviction AUC≈0.49(메모리 project_conviction_uninformative) 정직화 핵심 미보유 아이디어이고, ChromaDB 벡터 RAG 메모리(시맨틱 규칙/거부)는 grep 결과 부재(우리 history는 jsonl 최근N건뿐)→확장 여지 큼 |

## 📝 메모
- **전 자료 verified=true** — 미검증(⚠️) 항목 없음.
- **적용가능(2건)**: AsyncAlgoTrading/aat(명사·동사 콜백 분류 → 생각↔주문 단절 구조적 해결), pytransitions/transitions(명시 FSM으로 scenario_queue 손구현 정형화). 둘 다 통째 도입이 아닌 패턴/분류 모델 차용이며, pytransitions는 의존성 추가라 Codex 검토 전제.
- **통째 도입 reject(이중구현·과적합·실거래 인프라 리스크)**: nautilus_trader(23.5k★)·basana·aat·transitions·HMM 프레임워크 전부 — 우리가 이미 손구현 골격을 보유하므로 패턴 차용 한정.
- **학습루프(learning_loop) 변경 동반 항목 — codex_required 주의**: regimetry(Transformer 비지도)·CryptoMarket_Regime_Classifier(HMM→LSTM 2단)·MarketRegimeTrader(TDA·per-window 최적화)·qrak/LLM_trader(falsification·Reflection)는 모두 conviction/self_evolution/eligibility_map 등 학습루프에 닿을 수 있어 도입 시 Codex+quant 감사(lookahead·과적합) 전제. 특히 LSTM/Transformer/TDA는 lookahead·과적합 위험으로 즉용 보류.
- **최우선 차용 아이디어 2건**: (1) QuantStart의 '진입만 차단·청산은 항상 허용 + pickle 추론전용 + OOS 분리'를 §16-5 DEMOTE(hard→soft) 방향게이트 정통 근거로 인용, (2) qrak/LLM_trader의 'LLM 자기평가를 결정론 지표로 반증' + Reflection Engine + ChromaDB 메모리를 conviction AUC≈0.49 정직화 청사진으로 활용(ChromaDB 벡터 RAG는 현재 부재→확장 여지 큼).
