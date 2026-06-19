---
type: reference
title: "백테스팅·봇 프레임워크 (freqtrade/jesse/hummingbot/nautilus) — GitHub 자료 수집"
topic: backtest_frameworks
collection: github-2026-06-14
updated: 2026-06-14
source: "GitHub WebSearch+WebFetch 수집·검증 (Claude 워크플로)"
tags: [research/github, topic/backtest_frameworks]
---

# 백테스팅·봇 프레임워크 (freqtrade/jesse/hummingbot/nautilus) — GitHub 핫 자료

> **요약**: 우리는 이미 zero-lookahead simulator(`engine/infra/backtest/simulator.py`), walk-forward holdout 옵티마이저(`param_optimizer.py`), PF/Sharpe/MDD/expectancy 메트릭(`metrics.py`), CI 통계(`ci_stats.py`), 풍부한 시그널·차트패턴 엔진(`engine/decide/signal/*` 50+, `chart_patterns/*` head-shoulders·W/M·breakout·wedge·triangle), LLM 안전클램프(`action_executor.py` sanitize_response)를 보유해 업계 프레임워크와 구조적으로 상당히 겹친다. 훔칠 진짜 새 가치는 (1) jesse/vectorbt의 Monte Carlo trade-order shuffling·random-signal null-test — 우리 'conviction AUC 0.49' 과적합 의심을 robustness/유의성으로 검증하는 방법론이 코드에 전무하고, (2) nautilus의 backtest↔live 결정론 event-bus 패리티 — 우리 '생각↔주문 단절'(scenario_fire/regime_side_gate/executor)·backtest↔testnet 괴리의 정답 아키텍처이며, (3) freqtrade FreqAI식 특징→타깃 ML 재학습은 우리 self_evolution(가중치 EMA 적응)과 결이 다른 미보유 영역이다. 실거래/mainnet 발주·그리드 마틴게일 인프라는 정책상 무관.

## ⭐ 먼저 볼 것
- **jesse-ai/jesse** — Monte Carlo trade-order shuffling이 우리 'conviction AUC 0.49' 과적합 의심을 robustness로 검증하는 방법론, cohort 분석에 바로 이식 가능.
- **nautechsystems/nautilus_trader** — backtest↔live 결정론 event-bus 패리티가 우리 '생각↔주문 단절'·backtest↔testnet 괴리의 정답 아키텍처.
- **polakowo/vectorbt** — from_random_signals() null-hypothesis 검증으로 시그널 엣지가 랜덤 대비 유의한지 검증(conviction noise 의심 해소).
- **hummingbot/hummingbot** — controller/executor 분리로 주문 생애주기 캡슐화하는 패턴이 우리 거대함수 3개(1354/1288/953줄) 분해 참고가치 높음.

## 📦 자료 목록

### 1. [freqtrade/freqtrade](https://github.com/freqtrade/freqtrade) — ~51k ✅
- **분류**: framework
- **한줄**: Python 크립토 선물/현물 봇 프레임워크 — dry-run·백테스트·hyperopt·FreqAI ML·CCXT 30+거래소·Telegram/WebUI, 본 프로젝트와 가장 구조적으로 닮은 레퍼런스
- **핵심 기법**: FreqAI 적응형 ML 예측 모델(시장 적응 자가학습), Hyperopt 파라미터 최적화(Optuna 기반), look-ahead bias 자동 탐지 도구, dry-run 시뮬레이션 + sqlite 영속 trade 관리, pair whitelist/blacklist 동적 선택, 선물: Binance/OKX/Bybit/Gate/Kraken/Hyperliquid, TA-Lib 지표 + custom strategy 클래스(populate_indicators/entry/exit)
- **우리 프로젝트**: **부분보유** → `engine/infra/backtest/simulator.py, engine/infra/backtest/param_optimizer.py, engine/infra/backtest/metrics.py`
  - simulator.py 헤더가 'zero lookahead-bias event loop' 명시 + param_optimizer.py가 walk-forward holdout(in-sample 과적합 방지)·grid 옵티마이저 보유 = 백테/lookahead/hyperopt 핵심은 이미 있음. 단 FreqAI식 특징→타깃 ML 적응 재학습은 부재(grep FreqAI/sklearn/RandomForest 0건, self_evolution은 가중치 EMA 적응이지 ML 모델 아님). · 우리 봇의 핵심 약점(백테↔라이브 venue 분리·과적합·hyperopt 부재)을 정면으로 다루는 업계 표준. 특히 (1) look-ahead bias 탐지 도구는 우리 학습루프 lookahead 게이트(S0)와 직접 대조 가능, (2) FreqAI의 적응형 재학습 구조는 self_evolution/engine_params 학습루프 설계 참고, (3) dry-run 영속 모델은 paper_broker 회계 비교용. 단 우리는 실거래 차단이라 live 발주 경로는 무시.

### 2. [nautechsystems/nautilus_trader](https://github.com/nautechsystems/nautilus_trader) — ~23.5k ✅
- **분류**: framework
- **한줄**: Rust-native 결정론적 이벤트구동 트레이딩 엔진 — backtest↔live가 동일 코드 경로(no code change), nanosecond tick 해상도, OCO/OTO/iceberg 등 고급 주문
- **핵심 기법**: 단일 message bus 통한 결정론적 event-driven 아키텍처, research↔production 실행 패리티(동일 strategy 코드가 backtest/live 동일 실행), quote/trade tick·order book·bar·custom data nanosecond 해상도 백테스트, 고급 주문: IOC/FOK/GTC/GTD/post-only/reduce-only/iceberg + contingency(OCO/OUO/OTO), 다중 venue·instrument·strategy 동시 백테스트, Rust 코어 + Python control plane 하이브리드
- **우리 프로젝트**: **적용가능** → `없음`
  - scenario_fire.py는 '순수 함수(주문 X)+호출부 executor 경유'로 단절을 우회할 뿐 결정론 event-bus 패리티 아키텍처는 부재 — backtest↔live 동일 코드경로(메모리 noted 'backtest↔testnet 괴리'·'생각↔주문 단절'의 정답)는 우리가 없는 구조 패턴이라 재설계 청사진으로 훔칠 가치 높음(코드 이식 아님). · 우리 프로젝트의 가장 큰 구조 결함(메모리 노트: '모놀리식+토글이 버그원인', '생각↔주문 단절')에 대한 정답 아키텍처. (1) 결정론적 event-bus는 scenario_fire/regime_side_gate/executor 단절 문제 재설계 청사진, (2) backtest↔live 코드 패리티는 우리의 backtest vs testnet 괴리 문제(feedback_backtest_vs_testnet)에 대한 업계 해법, (3) reduce-only/contingency 주문 시맨틱은 protective_sl carve-out·TP1/TP2 ladder 설계 참고. 코드 이식보다 아키텍처 패턴 학습용.

### 3. [hummingbot/hummingbot](https://github.com/hummingbot/hummingbot) — ~18.9k ✅
- **분류**: framework
- **한줄**: 고빈도 마켓메이킹 봇 프레임워크 — V2 controllers/executors 아키텍처, CEX(CLOB)+DEX(AMM/CLOB) 140+ venue, Python+Cython
- **핵심 기법**: 모듈식 swappable 컴포넌트(controller/executor 분리), position executor·DCA executor 패턴(주문 생애주기 캡슐화), CLOB CEX + AMM/CLOB DEX 통합 마켓메이킹, Cython 가속 핫패스, 140+ trading venue connector 추상화
- **우리 프로젝트**: **부분보유** → `engine/execute/execution/executor.py, engine/execute/execution/pending_maker_lifecycle.py`
  - executor.py에 pending_maker_lifecycle(진입→partial_fill 생애주기) 캡슐화가 이미 있으나 거대함수(메모리 noted 1354/1288/953줄) 분해는 미완 — controller/executor 분리로 주문 생애주기 캡슐화하는 패턴은 우리 모듈 재설계(project_method_fixed_modular_restructure)에 직접 참고가치. 마켓메이킹 자체는 우리 방향 밖. · 마켓메이킹 자체는 우리 방향(지수관계·이벤트 방향성 매매)과 다르지만, executor/controller 분리 패턴이 핵심 가치다. 우리 메모리 노트의 '엔진 모듈 분리·호출'(project_method_fixed_modular_restructure) 재설계에서 position executor가 주문 생애주기(진입→partial fill→TP/SL→청산)를 캡슐화하는 방식은 우리의 거대함수 3개(1354/1288/953줄) 분해 시 참고 가치 높음. 단 GitHub README만으론 executor 내부가 안 드러남 — 실제 hummingbot/quants-lab 또는 docs 별도 확인 필요.

### 4. [jesse-ai/jesse](https://github.com/jesse-ai/jesse) — ~8k ✅
- **분류**: framework
- **한줄**: 크립토 백테스트 특화 Python 봇 — zero look-ahead-bias 다중TF/심볼 동시 백테스트 + Monte Carlo robustness + Optuna 최적화, AI(JesseGPT/MCP) 통합
- **핵심 기법**: zero look-ahead-bias 다중 timeframe/symbol 동시 백테스트, Monte Carlo 모드: trade-order shuffling(타이밍이 결과 좌우했는지) + candles-based 시뮬레이션, Optuna 하이퍼파라미터 최적화(min/max/default range 선언), size_to_qty() 등 리스크 기반 포지션 사이징 헬퍼(예: 자본 5%만), should_long()/go_long() boolean 로직 strategy 클래스, 300+ 지표 라이브러리, scikit-learn 호환 ML 파이프라인(ml_predict/ml_predict_proba)
- **우리 프로젝트**: **적용가능** → `없음`
  - Monte Carlo trade-order shuffling·candles 시뮬레이션이 우리 코드에 전무(grep monte_carlo/shuffle/permutation 0건, ci_stats.py도 Wald CI지 bootstrap/MC 아님) — 'conviction AUC 0.49' 과적합 의심(project_conviction_uninformative)을 robustness로 검증하는 방법론이 cohort 분석에 바로 이식 가능한 최고가치 신규기법. · 우리에게 가장 직접 유용한 두 기법: (1) Monte Carlo trade-order shuffling — 우리의 '과적합·승률 변별' 의심(conviction AUC 0.49, project_conviction_uninformative)을 robustness로 검증하는 방법론, cohort 분석에 바로 이식 가능. (2) zero look-ahead 다중TF 백테스트 — 우리 multi_tf/* 엔진(1m/3m/5m/15m)이 백테스트 가능해지는 설계. Optuna range 선언식은 hyperopt 부재 보완. 실거래 경로는 무시.

### 5. [kernc/backtesting.py](https://github.com/kernc/backtesting.py) — ~8.5k ✅
- **분류**: library
- **한줄**: 경량 event-driven 백테스트 라이브러리 — init()/next() 패턴, 내장 optimizer + heatmap, Kelly Criterion 포함 풍부한 성과 지표, indicator-agnostic
- **핵심 기법**: event-driven Strategy 클래스(init() 지표셋업 + next() 봉별 로직), 내장 grid optimizer + 파라미터 heatmap 시각화, Sharpe/Sortino/Calmar/MDD/Kelly Criterion 등 성과 지표 자동 산출, indicator-library-agnostic 설계(TA-Lib/pandas-ta 자유), interactive 시각화
- **우리 프로젝트**: **이미보유** → `engine/infra/backtest/simulator.py, engine/infra/backtest/metrics.py, engine/infra/backtest/param_optimizer.py`
  - event-driven Strategy(init/next)·내장 optimizer·PF/Sharpe/MDD 메트릭은 우리 simulator(event loop)+param_optimizer(grid)+metrics.py로 등가 보유. Kelly Criterion 산출만 kelly_sizing.py(Half Kelly)에 별도로 있고 백테 메트릭엔 없음(교차검증 소스로 일부 참고 여지). · freqtrade/jesse가 무겁다면 우리 단일 시그널 엔진(trend_pullback·breakdown_signal) 빠른 검증용 경량 도구. 특히 (1) 내장 Kelly Criterion 산출은 우리 kelly_sizing.py(Half Kelly Thorp 1962) 결과 교차검증, (2) event-driven next() 패턴이 우리 봉별 스캔 로직과 1:1 매핑돼 strategy 이식 용이, (3) optimizer heatmap은 SEQ/RR 임계(1.5/2.0) 과적합 시각 점검. vectorbt보다 복잡 전략·우리 코드 구조에 가까움.

### 6. [polakowo/vectorbt](https://github.com/polakowo/vectorbt) — ~7.9k ✅
- **분류**: library
- **한줄**: 벡터화 대규모 백테스트 엔진 — NumPy 배열에 수천 config 패킹 + Numba/Rust 가속, 10,000 파라미터 조합을 초 단위로 그리드서치
- **핵심 기법**: 벡터화: 수천 config를 NumPy 배열에 패킹해 동시 실행(루프 대신), Numba JIT + optional Rust 엔진 가속, Portfolio.from_signals()/from_holding()/from_random_signals() 시뮬레이션, run_combs()로 전 파라미터 순열 + heatmap, trade-level 지표(win rate·expectancy·profit factor)·drawdown·Sharpe/Sortino + QuantStats 연동, indicator factory(MA cross·Bollinger·TA-Lib/pandas-ta)
- **우리 프로젝트**: **적용가능** → `없음`
  - from_random_signals() 같은 null-hypothesis 검증(시그널 엣지가 랜덤 대비 유의한지)이 우리 코드에 부재(grep random_signal/null_hypo 0건) — conviction noise 의심 해소·임계 그리드스윕(over_extension/eligibility_map)에 직결. 단 벡터화는 path-dependent 청산(트레일/타임스톱) 표현 제약이라 우리 simulator 대체 아닌 보완(null-test 방법론만 훔침). · 우리 과적합 점검·임계 스윕에 최적. (1) 수천 파라미터 동시 백테스트는 over_extension_gate·eligibility_map·SEQ 임계를 그리드로 한 번에 검증(in-sample vs OOS 분리 가능 — 우리 forward cohort 게이트 정책과 정합), (2) from_random_signals()는 우리 시그널 엣지가 랜덤 대비 유의한지 null-hypothesis 검증(conviction noise 의심 해소), (3) trade-level expectancy/profit factor가 우리 net-R reconstructor와 교차검증 소스. 단 벡터화라 path-dependent 청산(트레일/타임스톱) 표현엔 제약 — 그 부분은 jesse/backtesting.py가 나음.

### 7. [je-suis-tm/quant-trading](https://github.com/je-suis-tm/quant-trading) — ~10.1k ✅
- **분류**: strategy-collection
- **한줄**: 13개 퀀트 전략 풀 Python 구현+백테스트 모음 — London Breakout, Heikin-Ashi, Awesome Oscillator, Dual Thrust, Parabolic SAR, Bollinger/RSI 패턴인식, Pair Trading 등
- **핵심 기법**: London Breakout — 타임존 정보차익 intraday opening-range breakout, Dual Thrust — opening range 임계 돌파 시 포지션 반전, Awesome Oscillator saucer 패턴 인식(high/low 평균 기반 MACD 변형), Bollinger Bands W-bottom/M-top 패턴 인식, RSI head-shoulder 패턴 탐지, Heikin-Ashi 노이즈 필터 모멘텀, Parabolic SAR 재귀 추세반전, Pair Trading 공적분(Engle-Granger) 통계차익, Monte Carlo 가격 시뮬레이션
- **우리 프로젝트**: **부분보유** → `engine/decide/signal/chart_patterns/double_pattern.py, engine/decide/signal/chart_patterns/head_shoulders.py, engine/decide/signal/session_range_breakout_signal.py, engine/observe/analysis/indicators.py`
  - Bollinger W/M·RSI head-shoulder·opening-range breakout는 chart_patterns/double_pattern·head_shoulders·session_range_breakout_signal로 이미 보유, parabolic_sar도 indicators.py에 있음. 미보유=Heikin-Ashi·Awesome Oscillator·pair trading 공적분(grep 0건, 문서에만 언급). ⚠️ frictionless 가정이라 우리 fee_edge(project_maker_fill_study) 재검증 필수. · 우리 메모리 노트 '시그널 다양성 우선'(feedback_signal_diversity)·'개별 차트패턴 엔진만 토글'(project_method_fixed_modular_restructure) 방향에 딱 맞는 독립 엔진 소스. (1) Bollinger W/M·RSI head-shoulder 패턴 인식은 reversal_candle.py/reversal* 엔진 보강, (2) London Breakout/Dual Thrust opening-range 로직은 day_15m breakout 트리거 정교화, (3) Awesome Oscillator saucer는 신규 momentum 엔진 후보. ⚠️ 무수수료(frictionless) 가정이라 우리 fee_edge(maker/taker가 생사, project_maker_fill_study) 관점 재검증 필수 — 그대로 net-R 신뢰 금지.

### 8. [enarjord/passivbot](https://github.com/enarjord/passivbot) — ~2k ✅
- **분류**: framework
- **한줄**: 선물 그리드/마틴게일 마켓메이커 봇 (Python+Rust) — contrarian 그리드 + EMA 컨텍스트 + wallet exposure 한도 + unstucking, Rust 진화적 옵티마이저
- **핵심 기법**: grid 기반 진입/청산(분할 주문으로 급변 흡수), 마틴게일식 평단가 개선(losing position 다중 double-down), EMA-derived context로 그리드 필터링, trailing entries/closes(임계 돌파 후 주문 = 반전 감지), wallet exposure limit 리스크 통제, unstucking 메커니즘(stuck 포지션 소액 손실 실현으로 정리), Rust orchestrator(live+backtest 일관 주문 계획) + 진화적 옵티마이저(수천 백테스트)
- **우리 프로젝트**: **무관** → `engine/risk/risk/duplicate_position_guard.py, engine/risk/risk/kelly_sizing.py`
  - martingale 평단/double-down은 '손실 버티기 절대 금지'(feedback_high_return) 정책 정면충돌이라 사이징 로직 이식 금지(반면교사). wallet exposure limit·unstucking은 우리 duplicate_guard/heat cap 대비 참고 여지뿐 — 핵심 가치(grid martingale)가 정책 밖이라 무관 판정. · 전략 철학(마틴게일 평단)은 우리 '손실 버티기 절대 금지'(feedback_high_return)와 정면 충돌 → 그리드/double-down 로직은 반면교사/미채택. 가치는 두 가지: (1) Rust orchestrator가 live와 backtest 주문 계획을 동일 코드로 공유하는 패턴(nautilus와 같은 패리티 사상) — 우리 backtest↔testnet 괴리 해법, (2) wallet exposure limit + unstucking은 우리 heat/concurrent cap·duplicate_guard 대비 정량 위험관리 참고. ⚠️ martingale 평단 진입은 우리 정책 위반이므로 사이징 로직 이식 금지.

### 9. [Drakkar-Software/OctoBot](https://github.com/Drakkar-Software/OctoBot) — ~6.1k ✅
- **분류**: framework
- **한줄**: 오픈소스 크립토 봇 — Grid/DCA/TradingView/AI(OpenAI·Ollama LLM) 전략 + tentacle 플러그인 + 내장 백테스트, CCXT 15+ 거래소
- **핵심 기법**: AI trading: OpenAI 모델 + 로컬 LLM(Ollama) 시장분석·매매결정, tentacle/plugin 확장 아키텍처(전략 swappable), Grid/DCA/crypto basket(인덱스형)/market-making 전략, TradingView 알림·Pine Script 신호 실행, 내장 백테스트 엔진(historical data + 시뮬레이션 포트폴리오) + paper trading
- **우리 프로젝트**: **부분보유** → `engine/learn/ai_native/llm_client.py, engine/learn/ai_native/action_executor.py, engine/learn/ai_native/llm_reviewer.py`
  - Ollama 로컬 LLM 매매결정 통합은 우리 ai_native/llm_client+action_executor(sanitize_response: SL후퇴방지·tier·confidence floor clamp)로 이미 동일 도메인 보유 — OctoBot의 LLM 안전클램프 유무·타임아웃/스키마 처리(우리 project_llm_saturation GBNF 대응)와 비교가치는 있으나 무검증 LLM 발주는 정책 금지. tentacle 플러그인=모듈 재설계 참고. · 우리 AI Native LLM 관리층(ollama/gemini 진입·포지션관리 제안)과 가장 직접 비교 대상. (1) OctoBot의 Ollama 로컬 LLM 통합 방식은 우리 LLM saturation 문제(project_llm_saturation — 단일 ollama 포화, GBNF schema)와 동일 도메인 — 프롬프트/스키마/타임아웃 처리 패턴 비교 가치 높음, (2) tentacle 플러그인 아키텍처는 우리 '개별 엔진만 토글' 모듈 재설계 참고. 단 LLM 매매결정의 안전 클램프(우리 sanitize_response/ActionExecutor)가 OctoBot에 어떻게 있는지 별도 확인 필요 — 무검증 LLM 발주는 우리 정책상 금지.

### 10. [botcrypto-io/awesome-crypto-trading-bots](https://github.com/botcrypto-io/awesome-crypto-trading-bots) — ~2.4k ✅
- **분류**: awesome-list
- **한줄**: 크립토 봇 개발 큐레이션 리스트 — 오픈소스 봇·TA 라이브러리·마켓데이터·데이터 제공자·차팅·백테스트 도구 색인
- **핵심 기법**: 오픈소스 봇 색인(Freqtrade·Backtrader·Hummingbot·Superalgos), TA 라이브러리(ta-lib·pandas-ta·ta4j), 마켓데이터(CCXT·python-binance·websocket 클라이언트), 데이터 제공자(CoinGecko·CoinMarketCap·CoinAPI), 차팅(TradingView Lightweight Charts), 백테스트·스크리너·데이터셋 생성 유틸
- **우리 프로젝트**: **검토필요** → `engine/observe/scanner/taker_flow_client.py, engine/observe/analysis/indicators.py`
  - awesome-list는 후속 탐색 index — 마켓데이터 라이브러리 섹션(무키 공개소스)은 우리 공개 Binance GET 클라이언트 보강 후보, pandas-ta는 우리 자체 indicators.py(자체구현, grep import pandas_ta 0건) 표준화 후보. ⚠️ 죽은링크·구버전 섞임 → 개별 항목 fetch 재검증 후 채택(unverified). · 추가 후속 탐색의 진입점(index). 우리에게 즉시 유용한 카테고리: (1) 마켓데이터 라이브러리 섹션 — 우리 공개 Binance GET 클라이언트(taker_flow/CVD/max_pain) 보강용 무키 소스 발굴, (2) TA 라이브러리 — pandas-ta가 우리 reversal/multi_tf 지표 산출 표준화 후보. ⚠️ awesome-list 특성상 죽은 링크·구버전 섞임 + 최근 커밋 활성도 명확히 확인 안 됨(91 commits, 날짜 미확인) → 개별 항목은 fetch 재검증 후 채택할 것(unverified entries).

## 🔗 우리 프로젝트(CRYPTO_PROJECT) 매핑

| # | 자료 | 판정 | 우리 모듈 | 근거 |
|---|---|---|---|---|
| 1 | freqtrade/freqtrade | 부분보유 | `engine/infra/backtest/simulator.py, engine/infra/backtest/param_optimizer.py, engine/infra/backtest/metrics.py` | simulator.py 헤더가 'zero lookahead-bias event loop' 명시 + param_optimizer.py가 walk-forward holdout(in-sample 과적합 방지)·grid 옵티마이저 보유 = 백테/lookahead/hyperopt 핵심은 이미 있음. 단 FreqAI식 특징→타깃 ML 적응 재학습은 부재(grep FreqAI/sklearn/RandomForest 0건, self_evolution은 가중치 EMA 적응이지 ML 모델 아님). |
| 2 | nautechsystems/nautilus_trader | 적용가능 | `없음` | scenario_fire.py는 '순수 함수(주문 X)+호출부 executor 경유'로 단절을 우회할 뿐 결정론 event-bus 패리티 아키텍처는 부재 — backtest↔live 동일 코드경로(메모리 noted 'backtest↔testnet 괴리'·'생각↔주문 단절'의 정답)는 우리가 없는 구조 패턴이라 재설계 청사진으로 훔칠 가치 높음(코드 이식 아님). |
| 3 | hummingbot/hummingbot | 부분보유 | `engine/execute/execution/executor.py, engine/execute/execution/pending_maker_lifecycle.py` | executor.py에 pending_maker_lifecycle(진입→partial_fill 생애주기) 캡슐화가 이미 있으나 거대함수(메모리 noted 1354/1288/953줄) 분해는 미완 — controller/executor 분리로 주문 생애주기 캡슐화하는 패턴은 우리 모듈 재설계(project_method_fixed_modular_restructure)에 직접 참고가치. 마켓메이킹 자체는 우리 방향 밖. |
| 4 | jesse-ai/jesse | 적용가능 | `없음` | Monte Carlo trade-order shuffling·candles 시뮬레이션이 우리 코드에 전무(grep monte_carlo/shuffle/permutation 0건, ci_stats.py도 Wald CI지 bootstrap/MC 아님) — 'conviction AUC 0.49' 과적합 의심(project_conviction_uninformative)을 robustness로 검증하는 방법론이 cohort 분석에 바로 이식 가능한 최고가치 신규기법. |
| 5 | kernc/backtesting.py | 이미보유 | `engine/infra/backtest/simulator.py, engine/infra/backtest/metrics.py, engine/infra/backtest/param_optimizer.py` | event-driven Strategy(init/next)·내장 optimizer·PF/Sharpe/MDD 메트릭은 우리 simulator(event loop)+param_optimizer(grid)+metrics.py로 등가 보유. Kelly Criterion 산출만 kelly_sizing.py(Half Kelly)에 별도로 있고 백테 메트릭엔 없음(교차검증 소스로 일부 참고 여지). |
| 6 | polakowo/vectorbt | 적용가능 | `없음` | from_random_signals() 같은 null-hypothesis 검증(시그널 엣지가 랜덤 대비 유의한지)이 우리 코드에 부재(grep random_signal/null_hypo 0건) — conviction noise 의심 해소·임계 그리드스윕(over_extension/eligibility_map)에 직결. 단 벡터화는 path-dependent 청산(트레일/타임스톱) 표현 제약이라 우리 simulator 대체 아닌 보완(null-test 방법론만 훔침). |
| 7 | je-suis-tm/quant-trading | 부분보유 | `engine/decide/signal/chart_patterns/double_pattern.py, engine/decide/signal/chart_patterns/head_shoulders.py, engine/decide/signal/session_range_breakout_signal.py, engine/observe/analysis/indicators.py` | Bollinger W/M·RSI head-shoulder·opening-range breakout는 chart_patterns/double_pattern·head_shoulders·session_range_breakout_signal로 이미 보유, parabolic_sar도 indicators.py에 있음. 미보유=Heikin-Ashi·Awesome Oscillator·pair trading 공적분(grep 0건, 문서에만 언급). ⚠️ frictionless 가정이라 우리 fee_edge(project_maker_fill_study) 재검증 필수. |
| 8 | enarjord/passivbot | 무관 | `engine/risk/risk/duplicate_position_guard.py, engine/risk/risk/kelly_sizing.py` | martingale 평단/double-down은 '손실 버티기 절대 금지'(feedback_high_return) 정책 정면충돌이라 사이징 로직 이식 금지(반면교사). wallet exposure limit·unstucking은 우리 duplicate_guard/heat cap 대비 참고 여지뿐 — 핵심 가치(grid martingale)가 정책 밖이라 무관 판정. |
| 9 | Drakkar-Software/OctoBot | 부분보유 | `engine/learn/ai_native/llm_client.py, engine/learn/ai_native/action_executor.py, engine/learn/ai_native/llm_reviewer.py` | Ollama 로컬 LLM 매매결정 통합은 우리 ai_native/llm_client+action_executor(sanitize_response: SL후퇴방지·tier·confidence floor clamp)로 이미 동일 도메인 보유 — OctoBot의 LLM 안전클램프 유무·타임아웃/스키마 처리(우리 project_llm_saturation GBNF 대응)와 비교가치는 있으나 무검증 LLM 발주는 정책 금지. tentacle 플러그인=모듈 재설계 참고. |
| 10 | botcrypto-io/awesome-crypto-trading-bots | 검토필요 | `engine/observe/scanner/taker_flow_client.py, engine/observe/analysis/indicators.py` | awesome-list는 후속 탐색 index — 마켓데이터 라이브러리 섹션(무키 공개소스)은 우리 공개 Binance GET 클라이언트 보강 후보, pandas-ta는 우리 자체 indicators.py(자체구현, grep import pandas_ta 0건) 표준화 후보. ⚠️ 죽은링크·구버전 섞임 → 개별 항목 fetch 재검증 후 채택(unverified). |

## 📝 메모
- 전 자료 verified=true(GitHub 수집·검증 완료). 미검증 표시 항목 없음.
- ⚠️ 개별 주의 항목:
  - **hummingbot** — GitHub README만으론 executor 내부가 안 드러남(실제 hummingbot/quants-lab 또는 docs 별도 확인 필요).
  - **je-suis-tm/quant-trading** — 무수수료(frictionless) 가정 → 우리 fee_edge(maker/taker가 생사, project_maker_fill_study) 재검증 필수, 그대로 net-R 신뢰 금지.
  - **passivbot** — martingale 평단 진입은 우리 '손실 버티기 절대 금지' 정책 위반 → 사이징 로직 이식 금지(반면교사용).
  - **OctoBot** — 무검증 LLM 발주는 우리 정책상 금지, 안전 클램프 유무 별도 확인 필요.
  - **awesome-crypto-trading-bots** — awesome-list 특성상 죽은 링크·구버전 섞임 + 최근 커밋 활성도 미확인(91 commits, 날짜 미확인) → 개별 항목 fetch 재검증 후 채택(unverified entries).
- 정책 불변: 실거래/mainnet 발주·그리드 마틴게일 인프라는 우리 실거래 차단 정책상 이식 대상 아님(아키텍처·방법론만 학습).
