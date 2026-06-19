---
type: reference
title: "강화학습·ML 트레이딩 (FinRL·딥러닝·LLM 시그널) — GitHub 자료 수집"
topic: rl_ml_trading
collection: github-2026-06-14
updated: 2026-06-14
source: "GitHub WebSearch+WebFetch 수집·검증 (Claude 워크플로)"
tags: [research/github, topic/rl_ml_trading]
---

# 강화학습·ML 트레이딩 (FinRL·딥러닝·LLM 시그널) — GitHub 핫 자료

> **요약**: 우리는 이미 LLM 멀티-provider 오케스트레이션(ollama+gemini, ModelRole 분리), decision logging+working-memory(response_log/engine_profile L3 EntryDecision), VIX/turbulence 레짐 게이팅, fee 왕복비용 정직 모델링을 보유 중이라 RL/LLM 트레이딩의 핵심 인프라는 이미 갖췄다. 훔칠 가치가 가장 큰 것은 (1) TradingAgents의 Bull/Bear 구조적 디베이트 — 우리 conviction 결합은 weighted_aggregator의 단순 가중합뿐이라 conviction AUC≈0.49(증거결합 실패) 문제를 적대적 토론 구조로 개선 가능하고, (2) FinGPT/LLM-Enhanced-Trading의 LLM 감성분류 — 우리 news_sentiment_gate는 키워드/regex severity 뿐이라 헤드라인 영향도 정교화 여지가 있다. RL agent·딥러닝 예측모델·point-in-time DB는 우리 코드에 없으나 실거래차단·페이퍼 환경 제약상 개념(turbulence 피처, 분포드리프트 재학습, fee-aware reward)만 차용 권장.

## ⭐ 먼저 볼 것
- **TauricResearch/TradingAgents** — Bull vs Bear 구조적 디베이트로 합의 도출하는 멀티에이전트 — 우리 conviction AUC≈0.49(증거결합 실패) 개선의 직접 레퍼런스.
- **tensortrade-org/tensortrade** — '0.1% 현실 수수료에서 commission이 수익 초과(-$295)'를 README가 실증 — 우리 fee-drag 근본분석을 외부 검증.
- **AI4Finance-Foundation/FinGPT** — LoRA 경량 LLM 감성분류 — 키워드/regex뿐인 우리 news_sentiment_gate를 로컬 ollama 환경에서 정교화하는 현실적 후보.
- **Ronitt272/LLM-Enhanced-Trading** — LLM 감성 confidence × 기술지표 융합의 구체 코드 — news_feed와 기존 시그널을 '어떻게 합치는가'의 실물 레퍼런스.

## 📦 자료 목록

### 1. [TauricResearch/TradingAgents](https://github.com/TauricResearch/TradingAgents) — ~86k ✅
- **분류**: framework
- **한줄**: 실제 트레이딩 회사 구조를 모방한 멀티에이전트 LLM 금융 트레이딩 프레임워크 (분석팀→연구팀 토론→트레이더→리스크매니저).
- **핵심 기법**: 역할 분리형 에이전트: Fundamentals/Sentiment/News/Technical Analyst → Bullish vs Bearish 연구원 구조적 토론(debate) → Trader → Risk Manager/Portfolio Manager 승인·기각, 구조적 디베이트(structured debate)로 기회 vs 리스크 균형 — 우리 expert-panel pivot/적대검증 패턴과 직결, LangGraph 기반 모듈식 그래프 오케스트레이션, 다중 LLM provider 지원 (OpenAI/Gemini/Claude/DeepSeek/Qwen/Ollama 등), Persistent Decision Logging: 과거 결정+실현수익+reflection 기록해 후속 분석 (우리 response_log/working memory와 동형)
- **우리 프로젝트**: **적용가능** → `engine/learn/ai_native/orchestrator.py + engine/learn/ai_native/weighted_aggregator.py + engine/decide/signal/engine_profile.py`
  - orchestrator.py·weighted_aggregator.py 확인: 우리 LLM 오케스트레이션과 다근거 결합은 보유하나 결합 방식이 compute_boosted_score(가중합)뿐 — engine_profile.py 의 bullish/bearish 판정은 단순 side 매칭(line 62)이고 Bull vs Bear '구조적 디베이트' 코드 없음(grep debate/adversarial 매칭은 reversal/regime 무관). conviction AUC≈0.49 결합실패 개선의 직접 레퍼런스. · 우리 AI Native LLM 관리층(ollama/gemini 진입·포지션관리 제안) + decision_id/response_log working-memory 배선의 레퍼런스 아키텍처. 특히 Bull/Bear 디베이트 → 합의 구조는 우리 conviction/attribution 학습루프와 conviction AUC≈0.49 문제(증거 결합) 개선 아이디어로 직접 차용 가능. Ollama provider 지원도 우리 환경과 일치.

### 2. [virattt/ai-hedge-fund](https://github.com/virattt/ai-hedge-fund) — ~60k ✅
- **분류**: agent-template
- **한줄**: 19개 전문 에이전트(투자대가 13 + 분석시그널 4 + 리스크/포트폴리오 2)로 구성된 AI 헤지펀드 PoC.
- **핵심 기법**: 에이전트 특화: Valuation/Sentiment/Fundamentals/Technicals 각각 독립 시그널 생성 후 합성, Risk Manager가 position limit 산정 → Portfolio Manager가 최종 주문 생성하는 리스크 제약 의사결정 순서, 독립 시그널을 포트폴리오 결정으로 합성(signal synthesis), 백테스팅 프레임워크 내장, 다중 LLM(OpenAI/Groq/Anthropic/DeepSeek)
- **우리 프로젝트**: **부분보유** → `engine/risk/risk/risk_engine.py + engine/execute/execution/grade_sizing.py + engine/execute/execution/executor.py`
  - Risk Manager→Portfolio Manager(limit 선적용 후 주문) 순서는 우리 risk_engine→사이징(grade_sizing)→executor 파이프라인으로 이미 구현됨. 독립 시그널 합성도 multi-engine confluence+eligibility(P1)로 보유 — 새 가치는 19-agent 특화 분리 패턴의 대조군뿐이라 부분보유. · Risk Manager → Portfolio Manager 순서(position limit 선적용 후 주문)는 우리 risk_engine → 사이징 → executor 파이프라인 검증의 좋은 대조군. 독립 시그널 합성 구조는 우리 multi-engine confluence + eligibility 층(P1)과 직접 비교 가능. 다만 주식 펀더멘털 중심이라 크립토 선물 적용엔 시그널 에이전트 부분만 차용 권장.

### 3. [microsoft/qlib](https://github.com/microsoft/qlib) — ~44k ✅
- **분류**: framework
- **한줄**: 마이크로소프트의 AI 지향 퀀트 투자 플랫폼 — 데이터처리→모델학습→백테스트 전체 ML 파이프라인 + RL 주문집행 + RD-Agent 자동화.
- **핵심 기법**: 20+ 예측모델: XGBoost/LightGBM/CatBoost/TabNet (트리), LSTM/GRU/Transformer/Localformer/TCN (딥러닝), GATs/ALSTM/TFT/TRA/ADARNN (attention), RL 주문집행: TWAP, PPO, OPDS(Oracle Policy Distillation) — 슬리피지/수수료 최소화 집행, DDG-DA 등 market dynamics/distribution drift 대응 rolling 재학습 (레짐 변화 대응), Alpha158/Alpha360 팩터셋 + Point-in-Time DB로 lookahead bias 차단, RD-Agent: LLM 자율 에이전트가 팩터 마이닝·모델 최적화 자동화
- **우리 프로젝트**: **적용가능** → `없음 (예측모델·point-in-time DB) / 부분: engine/infra/state/regime_state.py + engine/macro_bias.py`
  - grep LSTM/Transformer/XGBoost/torch/sklearn 전부 미검출 — ML 예측모델·RD-Agent·Point-in-Time DB 코드 없음. DDG-DA 분포드리프트 rolling 재학습 개념은 우리 regime_state(dwell hysteresis)·macro_bias 와 동형이라 개념 차용 가치. 코드 규모상 모듈·개념 위주. · Point-in-Time DB / lookahead 차단 설계가 우리 백테↔테스트넷 분리 + lookahead 검증(Codex S0) 도리와 정확히 일치 — 우리 calibration lookahead 버그(120s→2s) 같은 류 예방 레퍼런스. DDG-DA의 distribution drift rolling 재학습은 우리 macro regime/hysteresis 설계의 정통 구현 참고. TFT/Transformer 예측모델은 우리 분봉 시그널 엔진 고도화 후보. 코드 규모 크니 개념·모듈 차용 위주.

### 4. [AI4Finance-Foundation/FinGPT](https://github.com/AI4Finance-Foundation/FinGPT) — ~20k ✅
- **분류**: library
- **한줄**: 오픈소스 금융 LLM — LoRA 파인튜닝 기반 금융 감성분석/NER/헤드라인 분류 + FinGPT-Forecaster.
- **핵심 기법**: LoRA/QLoRA + 8bit 양자화로 Llama2/Falcon/ChatGLM2 등 경량 파인튜닝, 금융 감성분석 (벤치 weighted F1 0.882), NER, relation extraction, 헤드라인 시장영향 분류, RAG 프레임워크로 컨텍스트 보강, 실시간 뉴스/트윗 감성 라벨링 파이프라인, FinGPT-Forecaster: 뉴스 분석 + 재무데이터 결합 가격예측
- **우리 프로젝트**: **적용가능** → `engine/risk/risk/news_sentiment_gate.py + engine/observe/scanner/news_feed.py`
  - news_sentiment_gate.py 의 classify_headline 은 _KEYWORD_IMPACT regex 패턴 매칭(line 64-79)뿐 — LLM 감성분류 없음. FinGPT(LoRA 경량모델)류 headline severity 정교화가 로컬 ollama 환경에 현실적 차용. 단 events.py news_sentiment 도먼트라 observe 부터 신중. · 우리 social_monitor/news_feed → snapshot.news → 진입 컨텍스트 배선(CRYPTO_NEWS_FEED) 고도화에 직접 적용 가능. 현재 우리는 키워드/severity 기반(news_sentiment_gate)인데, FinGPT류 LLM 감성분류로 headline severity 정교화 가능. 단 우리는 도먼트 news_sentiment 게이트(events.py)라 신중 — observe부터. 로컬 ollama 환경에선 LoRA 경량 모델 차용이 현실적.

### 5. [AI4Finance-Foundation/FinRL](https://github.com/AI4Finance-Foundation/FinRL) — ~15k ✅
- **분류**: framework
- **한줄**: 최초의 오픈소스 금융 강화학습 프레임워크 — 주식/크립토/HFT/포트폴리오 배분용 DRL 에이전트 train-test-trade 파이프라인.
- **핵심 기법**: DRL 에이전트: A2C, DDPG, PPO, TD3, SAC (포지션·배분 정책 학습), 피처엔지니어링: MACD/RSI/Bollinger Bands/MA + turbulence index + VIX 통합, 3계층 모듈: market environment → DRL agent → application (train-test-trade), 14+ 데이터소스(Binance 포함) 통합, 크립토 트레이딩·포트폴리오 배분 환경 내장
- **우리 프로젝트**: **부분보유** → `engine/macro_bias.py + engine/risk/risk/regime_limits.py (turbulence/VIX) / RL agent 없음`
  - grep VIX 검출: macro_bias.py·regime_limits.py 가 VIX≥25 등 turbulence-style 리스크 게이팅 이미 구현(FinRL turbulence index와 동형). 단 DRL 에이전트(PPO/SAC/A2C) 코드는 없고 실거래차단·페이퍼 제약상 환경(state/reward) 설계+Binance 어댑터 개념만 차용 권장. · turbulence index + VIX 기반 리스크 게이팅은 우리 macro_regime(VIX≥25 등)·kill_switch 설계와 동형 — 정통 구현 대조군. DRL 알고 자체보다, 환경(state/reward/action) 설계와 turbulence 게이팅 피처가 우리 regime_classifier observe 층에 차용 가능. 단 DRL 학습은 우리 실거래차단·페이퍼 환경에선 백테 데이터 학습으로만 (lookahead 주의). Binance 데이터 어댑터 직접 참고 가능.

### 6. [AI4Finance-Foundation/FinRobot](https://github.com/AI4Finance-Foundation/FinRobot) — ~7k ✅
- **분류**: agent-template
- **한줄**: LLM 기반 금융 분석 AI 에이전트 플랫폼 — Perception-Brain-Action 워크플로 + Financial Chain-of-Thought.
- **핵심 기법**: Financial Chain-of-Thought(CoT) 프롬프팅으로 복잡 분석 분해, Perception-Brain-Action 워크플로: 데이터수집 → LLM추론 → 실행, Smart Scheduler + Director Agent가 성능지표 기반 LLM 작업 할당(멀티 LLM 라우팅), 시장예측/문서분석/트레이딩전략/리스크 8개 전문 에이전트, 다중 데이터소스(Finnhub/Yahoo/SEC) 통합
- **우리 프로젝트**: **이미보유** → `engine/learn/ai_native/llm_client.py + engine/learn/ai_native/orchestrator.py`
  - llm_client.py 확인: ModelRole(SCENARIO/POSITION_MANAGER/REALTIME 등)별 ollama/gemini 라우팅 + 성능기반 역할분담(project_llm_saturation)이 Director Agent·Smart Scheduler 패턴을 이미 구현. CoT 프롬프트도 context_builder(compact/full, GBNF schema) 보유. 새 가치는 미미. · Director Agent의 성능지표 기반 LLM 라우팅은 우리 ollama/gemini 역할분담(project_llm_saturation: 단일 ollama 포화→역할분담) 설계의 정통 레퍼런스. CoT 프롬프팅 구조는 우리 LLM 관리층 프롬프트(compact vs full, GBNF schema)의 reasoning 품질 개선에 참고. 주식 리서치 중심이라 에이전트 오케스트레이션 패턴만 차용 권장.

### 7. [tensortrade-org/tensortrade](https://github.com/tensortrade-org/tensortrade) — ~6k ✅
- **분류**: framework
- **한줄**: 조합 가능한 컴포넌트(환경/액션/리워드/데이터피드)로 RL 트레이딩 에이전트를 구축·평가·배포하는 프레임워크.
- **핵심 기법**: 조합형 모듈: ActionScheme(BSH 등)/RewardScheme(Position-Based Returns)/Observer/Portfolio 독립 결합, Exchange 시뮬레이터에 commission 설정 가능 — 수수료 영향 정직 모델링, PPO 에이전트 + Ray RLlib 분산학습 + Optuna 하이퍼파라미터 최적화, DataFeed 파이프라인으로 시장데이터 스트리밍, BTC/USD 학습 사례 포함
- **우리 프로젝트**: **부분보유** → `engine/execute/execution/cost_model.py + engine/execute/execution/slippage_model.py + engine/execute/execution/scenario_queue.py`
  - ⭐ commission 정직 모델링은 cost_model.py(round_trip_fee_pct=2·fee_rate, _DEFAULT_TAKER_FEE_RATE=0.0004)+slippage_model 로 이미 보유 — TensorTrade의 '0.1% 수수료에 거래 빈도가 수익 초과' 실증은 우리 fee-drag 근본분석(project_low_freq_root_cause)을 외부 검증. ActionScheme/RewardScheme 분리는 우리 관찰/진입/관리 모듈 재설계 패턴 참고. · ⭐ 가장 직접적 교훈: README 결과가 '0% 수수료에선 +수익이나 0.1% 현실 수수료에선 빈번 거래로 commission이 수익 초과(-$295)'를 실증 — 우리 봇의 fee-drag 근본원인 분석(project_low_freq_root_cause: 저변동 진입 fee-drag)과 정확히 일치하는 외부 검증. maker_fill_study/메이커 체결 연구의 '수수료가 생사' 결론을 뒷받침. ActionScheme/RewardScheme 분리 설계는 우리 모듈 재설계(관찰/진입/관리 분리) 패턴 참고.

### 8. [Ronitt272/LLM-Enhanced-Trading](https://github.com/Ronitt272/LLM-Enhanced-Trading) — ~44 (small but real) ✅
- **분류**: paper-impl
- **한줄**: FinGPT 감성 + 기술지표 융합으로 buy/sell/hold 시그널을 생성하는 엔드투엔드 트레이딩 시스템 (논문 arxiv 2502.01574 구현).
- **핵심 기법**: FinGPT(LoRA) 감성분류 + confidence logits를 시그널에 결합, 멀티소스: Finnhub WebSocket(가격) + NewsAPI(뉴스) + PRAW(Reddit), 기술지표 4종: SMA crossover, RSI, Stochastic Oscillator, breakout, 감성 confidence score × 기술지표 융합 시그널 파이프라인, VWAP 분단위 스무딩, 백테스트(2022-2023)로 Sharpe 0.34→3.47(TSLA) 개선 주장
- **우리 프로젝트**: **적용가능** → `engine/observe/scanner/news_feed.py + engine/decide/signal/engine_profile.py (conviction)`
  - news_feed(LLM감성)와 기술시그널을 '어떻게 합치는가'의 구체 코드 — confidence logits를 시그널 가중에 결합하는 방식은 우리 conviction 가중(engine_profile)에 직접 참고. 단 Sharpe 0.34→3.47은 단일종목 과적합이라 융합 '구조'만 차용·수치 무시. · 작은 repo(~44 stars)지만 toy가 아닌 논문 구현 + 실제 감성×기술지표 융합 코드 — 우리가 news_feed(LLM 감성)와 기존 기술 시그널을 '어떻게 합치는가'의 구체 레퍼런스. confidence logits를 시그널 가중에 쓰는 방식은 우리 conviction 가중 설계에 참고. 단 Sharpe 0.34→3.47은 과적합/단일종목 결과라 그대로 신뢰 금지 — 융합 '구조'만 차용, 수치는 무시.

### 9. [leoncuhk/awesome-quant-ai](https://github.com/leoncuhk/awesome-quant-ai) — ~370 ✅
- **분류**: awesome-list
- **한줄**: AI/ML/LLM 중심 퀀트 투자·트레이딩 자료 큐레이션 — 2025/2026 최신 LLM 에이전트·foundation model 포함.
- **핵심 기법**: LLM 트레이딩 에이전트 모음: TradingAgents/FinRobot/FinGPT/FinRL/Vibe-Trading, Transformer 시계열 foundation model: Chronos(Amazon)/TimesFM(Google)/Moirai(Salesforce) zero-shot 예측, Diffusion 합성데이터: DeepMarket/FinDiff/FTS-Diffusion (현실적 시장 시나리오 생성), DeFi/온체인: Flashbots MEV, DefiLlama, 프레임워크: Backtrader/Zipline/TensorTrade/Ray RLlib
- **우리 프로젝트**: **검토필요** → `없음`
  - awesome-list(인덱스) — Chronos/TimesFM zero-shot 시계열 foundation model(학습없이 분봉예측 후보), Diffusion 합성데이터(저빈도 cohort n<30 우회)는 우리 직접 미보유 항목이라 후속 탐색 출발점으로 검토 가치. 그 자체는 코드 아님. · 별 368개로 규모는 작지만 가장 최신(2026 항목 포함)이고 LLM·foundation-model 중심이라 우리 주제에 정확히 부합하는 인덱스. Chronos/TimesFM 같은 zero-shot 시계열 foundation model은 우리 분봉 예측 엔진의 '학습 없이 즉시 적용' 후보로 탐색 가치. Diffusion 합성데이터는 우리 백테 데이터 부족(저빈도 cohort n<30) 문제의 우회 아이디어. 이 리스트로 후속 탐색 출발점 삼기 권장.

### 10. [wilsonfreitas/awesome-quant](https://github.com/wilsonfreitas/awesome-quant) — ~27k ✅
- **분류**: awesome-list
- **한줄**: 퀀트 금융 라이브러리·패키지·자료 종합 큐레이션 (다언어, RL/ML 트레이딩·백테스트·지표·데이터소스).
- **핵심 기법**: 백테스팅 엔진·알고 트레이딩 플랫폼·집행 프레임워크 카테고리, ML 섹션: RL for trading, 예측모델, 피처엔지니어링, 기술지표 라이브러리·시그널 생성 도구, 포트폴리오 최적화·리스크 메트릭·성과분석, 다언어(Python/R/Julia/C++/Rust) 구현
- **우리 프로젝트**: **무관** → `없음`
  - 범용 퀀트 라이브러리 인덱스 — RL/LLM 우리 주제엔 awesome-quant-ai가 더 집중적이고, 지표/백테 도구는 우리가 이미 engine/observe/analysis/* 자체 구현(indicators.py 등) 보유. 신규 차용 포인트 약함. · 범용 퀀트 인프라 인덱스 — 우리가 필요한 지표 라이브러리(우리 trend_pullback/multi_tf 지표 검증용), 백테 엔진(vectorbt/pybroker), 리스크/포폴 최적화 도구를 찾는 출발점. AI 특화는 아니지만 활발히 유지(MCP 통합 등 최신 추가)되어 일반 퀀트/TA 도구 발굴에 유용. 단 항목이 방대해 우리 주제(RL/LLM)엔 awesome-quant-ai가 더 집중적.

## 🔗 우리 프로젝트(CRYPTO_PROJECT) 매핑

| # | 자료 | 판정 | 우리 모듈 | 근거 |
|---|---|---|---|---|
| 1 | TauricResearch/TradingAgents | 적용가능 | `engine/learn/ai_native/orchestrator.py + engine/learn/ai_native/weighted_aggregator.py + engine/decide/signal/engine_profile.py` | orchestrator.py·weighted_aggregator.py 확인: 결합 방식이 compute_boosted_score(가중합)뿐 — engine_profile.py 의 bullish/bearish 판정은 단순 side 매칭(line 62)이고 Bull vs Bear '구조적 디베이트' 코드 없음. conviction AUC≈0.49 결합실패 개선의 직접 레퍼런스. |
| 2 | virattt/ai-hedge-fund | 부분보유 | `engine/risk/risk/risk_engine.py + engine/execute/execution/grade_sizing.py + engine/execute/execution/executor.py` | Risk Manager→Portfolio Manager(limit 선적용 후 주문) 순서는 risk_engine→사이징(grade_sizing)→executor 로 이미 구현. 독립 시그널 합성도 multi-engine confluence+eligibility(P1)로 보유 — 새 가치는 19-agent 분리 패턴 대조군뿐. |
| 3 | microsoft/qlib | 적용가능 | `없음 (예측모델·point-in-time DB) / 부분: engine/infra/state/regime_state.py + engine/macro_bias.py` | grep LSTM/Transformer/XGBoost/torch/sklearn 전부 미검출 — ML 예측모델·RD-Agent·Point-in-Time DB 코드 없음. DDG-DA 분포드리프트 rolling 재학습 개념은 regime_state(dwell hysteresis)·macro_bias 와 동형이라 개념 차용 가치. |
| 4 | AI4Finance-Foundation/FinGPT | 적용가능 | `engine/risk/risk/news_sentiment_gate.py + engine/observe/scanner/news_feed.py` | news_sentiment_gate.py 의 classify_headline 은 _KEYWORD_IMPACT regex 패턴 매칭(line 64-79)뿐 — LLM 감성분류 없음. FinGPT(LoRA 경량모델)류 headline severity 정교화가 로컬 ollama 환경에 현실적 차용. 단 events.py news_sentiment 도먼트라 observe 부터. |
| 5 | AI4Finance-Foundation/FinRL | 부분보유 | `engine/macro_bias.py + engine/risk/risk/regime_limits.py (turbulence/VIX) / RL agent 없음` | grep VIX 검출: macro_bias.py·regime_limits.py 가 VIX≥25 등 turbulence-style 리스크 게이팅 이미 구현(FinRL turbulence index와 동형). DRL 에이전트(PPO/SAC/A2C) 코드는 없고 실거래차단·페이퍼 제약상 환경 설계+Binance 어댑터 개념만 차용. |
| 6 | AI4Finance-Foundation/FinRobot | 이미보유 | `engine/learn/ai_native/llm_client.py + engine/learn/ai_native/orchestrator.py` | llm_client.py 확인: ModelRole(SCENARIO/POSITION_MANAGER/REALTIME 등)별 ollama/gemini 라우팅 + 성능기반 역할분담이 Director Agent·Smart Scheduler 패턴 이미 구현. CoT 프롬프트도 context_builder(compact/full, GBNF schema) 보유. 새 가치 미미. |
| 7 | tensortrade-org/tensortrade | 부분보유 | `engine/execute/execution/cost_model.py + engine/execute/execution/slippage_model.py + engine/execute/execution/scenario_queue.py` | ⭐ commission 정직 모델링은 cost_model.py(round_trip_fee_pct=2·fee_rate, _DEFAULT_TAKER_FEE_RATE=0.0004)+slippage_model 로 이미 보유 — TensorTrade의 '0.1% 수수료에 거래 빈도가 수익 초과' 실증이 우리 fee-drag 근본분석(project_low_freq_root_cause)을 외부 검증. ActionScheme/RewardScheme 분리는 모듈 재설계 참고. |
| 8 | Ronitt272/LLM-Enhanced-Trading | 적용가능 | `engine/observe/scanner/news_feed.py + engine/decide/signal/engine_profile.py (conviction)` | news_feed(LLM감성)와 기술시그널을 '어떻게 합치는가'의 구체 코드 — confidence logits를 시그널 가중에 결합하는 방식은 conviction 가중(engine_profile)에 직접 참고. 단 Sharpe 0.34→3.47은 단일종목 과적합이라 융합 '구조'만 차용·수치 무시. |
| 9 | leoncuhk/awesome-quant-ai | 검토필요 | `없음` | awesome-list(인덱스) — Chronos/TimesFM zero-shot 시계열 foundation model(학습없이 분봉예측 후보), Diffusion 합성데이터(저빈도 cohort n<30 우회)는 우리 미보유 항목이라 후속 탐색 출발점으로 검토 가치. 그 자체는 코드 아님. |
| 10 | wilsonfreitas/awesome-quant | 무관 | `없음` | 범용 퀀트 라이브러리 인덱스 — RL/LLM 우리 주제엔 awesome-quant-ai가 더 집중적이고, 지표/백테 도구는 engine/observe/analysis/* 자체 구현(indicators.py 등) 보유. 신규 차용 포인트 약함. |

## 📝 메모
- 전 자료 10건 모두 verified=true (미검증 항목 없음).
- ⭐ 최우선 차용 2건: (1) TradingAgents의 Bull/Bear 구조적 디베이트 → 우리 weighted_aggregator 단순 가중합이 conviction AUC≈0.49(증거결합 실패)를 못 푸는 문제의 직접 처방, (2) FinGPT/LLM-Enhanced-Trading의 LLM 감성분류 → 키워드/regex뿐인 news_sentiment_gate 정교화. 단 news_sentiment 게이트는 events.py에서 도먼트이므로 observe부터 신중.
- ⚠️ 수치 주의: Ronitt272/LLM-Enhanced-Trading의 Sharpe 0.34→3.47은 단일종목(TSLA) 과적합 가능성 — 융합 '구조'만 차용하고 수치는 무시. TensorTrade의 commission 실증(-$295)은 trade-level 일반 교훈이라 우리 fee-drag 분석을 외부 검증하는 가치.
- 이미 보유 인프라(차용 불요): FinRobot의 Director Agent/Smart Scheduler 멀티 LLM 라우팅 → llm_client.py ModelRole 라우팅으로 보유. FinRL turbulence/VIX 게이팅 → macro_bias.py·regime_limits.py로 보유. ai-hedge-fund Risk→Portfolio 순서 → risk_engine→사이징→executor로 보유.
- RL agent(PPO/SAC/A2C)·딥러닝 예측모델(LSTM/Transformer)·Point-in-Time DB는 우리 코드에 없음(grep 미검출). 실거래차단·페이퍼 환경 제약상 개념(turbulence 피처, 분포드리프트 rolling 재학습, fee-aware reward)만 차용 권장 — DRL 학습은 백테 데이터로만, lookahead 주의.
