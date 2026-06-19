---
type: reference
title: "AI 에이전트·LLM 트레이딩 (프롬프트·에이전트 프레임워크) — GitHub 자료 수집"
topic: ai_agent_prompts
collection: github-2026-06-14
updated: 2026-06-14
source: "GitHub WebSearch+WebFetch 수집·검증 (Claude 워크플로)"
tags: [research/github, topic/ai_agent_prompts]
---

# AI 에이전트·LLM 트레이딩 (프롬프트·에이전트 프레임워크) — GitHub 핫 자료

> **요약**: 우리 AI Native 코어(`engine/learn/ai_native/*`)는 멀티프로바이더(ollama/gemini) 라우팅·dual_review(Bull/Bear 디베이트의 경량 버전)·self_evolution(persona/weapon/trigger delta)·weighted_aggregator·reflection history(load_recent_responses→orchestrator 배선 완료)·비동기 propose→stale-drop→apply 파이프라인을 이미 갖춰, 대형 멀티에이전트 프레임워크들이 제시하는 구조 대부분에 실제 대응 파일이 존재한다(즉 통째 도입은 불필요·금지). 훔칠 가치가 있는 진짜 새 축은 3가지로 좁혀진다: (1) qrak/LLM_trader·Vibe-Trading의 유사도 기반 과거사례 검색 주입(ChromaDB/vector — 우리는 history가 단순 최근 N건 시간순뿐, 시장 유사도 검색 부재), (2) 멀티모달 차트-비전 LLM 진입분석(우리 차트 PNG는 daily-retro 사후 렌더 전용·LLM 진입판단에 미투입), (3) CryptoTrade·TradeTrap 등 논문 출처의 reflection/lookahead 방법론과 신뢰성 비판 — 우리 conviction AUC≈0.49(변별 0)·enforce 전 cohort 게이트 정당화에 학술 인용 근거로 직접 사용 가능. 나머지는 이미보유/부분보유로 비교설계용.

## ⭐ 먼저 볼 것
- **qrak/LLM_trader** — 우리 봇과 거의 1:1로 겹치는 코드 패턴 밀도(유사도 검색 주입·reflection 규칙합성·1.5 R:R·guard 파이프라인·페이퍼 전용) + 차트 비전이라는 신규 축까지, 구현 디테일 차용 가치가 가장 큼.
- **HKUDS/Vibe-Trading** — self-evolving skills + Shadow Account가 우리 self_evolution/shadow_runner와 개념 정확 대응, Alpha Zoo 팩터 결합·reproducible run card는 eligibility_map/attribution 추적성 보강의 진짜 새 재료.
- **Xtra-Computing/CryptoTrade** — Reflection(직전 결과로 다음 결정 보정)이 우리 결정-피드백 작업기억(history)과 1:1, 논문(EMNLP 2024) 출처라 lookahead/confidence 방법론을 학술 정당화 근거로 직접 인용 가능.
- **Tom-roujiang/Awesome-LLM-Quantitative-Trading-Papers** — TradeTrap(LLM 신뢰성 비판)·Arena/benchmark가 우리 conviction 변별0·shadow_runner forward·cohort n≥30 게이트를 학술표준과 대조하는 enforce 전 정당화 인용처.

## 📦 자료 목록

### 1. [TauricResearch/TradingAgents](https://github.com/TauricResearch/TradingAgents) — ~86k ✅
- **분류**: framework
- **한줄**: 실제 트레이딩펌 구조를 모사한 멀티에이전트 LLM 트레이딩 프레임워크 — 분석팀/리서치 토론/트레이더/리스크매니저 역할 분업.
- **핵심 기법**: 역할 분업 에이전트: Fundamentals/Sentiment/News/Technical Analyst + Bull vs Bear Researcher 토론 + Trader + Risk Manager + Portfolio Manager, LangGraph 기반 상태머신 + checkpoint resume (장애 복구), 기술지표 MACD/RSI를 분석가 프롬프트에 주입, 구조화 출력(structured-output) 에이전트로 의사결정 파싱 안정화, 다중 LLM 프로바이더 추상화 (OpenAI/Anthropic/Google/DeepSeek/Ollama 등) + temperature 비결정성 설계, decision logging + 실현수익(realized return) 추적
- **우리 프로젝트**: **부분보유** → `engine/learn/ai_native/llm_reviewer.py (dual_review:322, conservative_action_on_disagreement:54), engine/learn/ai_native/llm_client.py (LLMProvider OLLAMA/GEMINI, ModelRole), engine/learn/ai_native/orchestrator.py (stale-drop/proposal 파이프라인)`
  - 멀티프로바이더 추상화·구조화출력·decision logging·역할분업 LLM·장애복구(stale-drop 15s + price-drift cap)는 grep로 실재 확인(llm_client.py LLMProvider, orchestrator.py _proposal_max_age_sec). Bull/Bear 디베이트→RiskManager 승인 패턴만 dual_review가 경량 대응 — 다단 토론 구조는 미보유(우리 단일 ollama 포화 project_llm_saturation 고려 선별). · 우리 AI Native LLM 관리층(진입·포지션관리 제안)의 정공법 참조. 특히 Bull/Bear 디베이트 → Risk Manager 승인/거부 패턴은 우리 conviction·attribution 학습루프와 sanitize/clamp 게이트 설계에 직접 대응. LangGraph checkpoint resume는 우리 비동기 ollama 제안 stale-drop/재시도 설계와 비교 가치. 단 ours는 ollama/gemini 경량모델 + record-only observe 철학이라, 무거운 멀티콜 토론은 우리 단일 ollama 포화 이슈(project_llm_saturation) 고려해 선별 차용.

### 2. [virattt/ai-hedge-fund](https://github.com/virattt/ai-hedge-fund) — ~60k ✅
- **분류**: agent-template
- **한줄**: 유명 투자자 페르소나 14종 + 기능 에이전트(Valuation/Sentiment/Fundamentals/Technicals/Risk/Portfolio)로 의사결정하는 AI 헤지펀드 PoC(교육용).
- **핵심 기법**: 투자자 페르소나 프롬프트 엔지니어링 (Buffett/Munger/Burry/Wood 등 — 각기 다른 판단 프라이어), Risk Manager → Portfolio Manager 2단 게이트로 최종 포지션 승인, intrinsic value/valuation 에이전트 + 기술/센티먼트 에이전트 병렬 → 합의, 로컬 Ollama 포함 멀티 프로바이더 폴백, poetry backtester로 히스토리 검증 루프
- **우리 프로젝트**: **부분보유** → `engine/observe/analysis/market_bias/aggregator.py (COMPONENT_WEIGHTS 가중집계), engine/observe/analysis/engine_eligibility.py (조건별 net-R 포켓), engine/infra/backtest/simulator.py`
  - 페르소나=서로 다른 판단 프라이어 결합은 market_bias/aggregator.py COMPONENT_WEIGHTS 가중평균 + engine_eligibility.py(엔진×조건 net-R)가 구조적으로 대응(grep 확인). Risk→Portfolio 2단 게이트도 risk_engine/gate_policy 보유. '투자자 페르소나'라는 명시적 프라이어 라벨링은 미보유 — conviction 변별 0 반면교사 가치만. · 페르소나=서로 다른 판단 프라이어를 한 결정에 결합하는 패턴이, 우리의 alpha combination/eligibility 층(서로 독립적인 엣지 결합) 설계와 직결. 우리가 conviction AUC≈0.49(변별 0) 문제를 겪는 만큼, '여러 페르소나 점수 → 집계' 구조가 어떻게 informative해지는지(혹은 안 되는지) 반면교사로 유용. backtester 워크플로 구조 참고. 주식 중심이라 크립토 funding/OI는 직접 미적용.

### 3. [HKUDS/AI-Trader](https://github.com/HKUDS/AI-Trader) — ~20k ✅
- **분류**: framework
- **한줄**: 여러 AI 에이전트가 페이퍼 트레이딩($100K 모의자본)으로 경쟁·신호발행·카피트레이딩하는 agent-native 플랫폼(리더보드).
- **핵심 기법**: skill 기반 표준 통합(에이전트가 통합가이드 읽고 즉시 합류) — 에이전트 plug-in 아키텍처, FastAPI 백엔드 + 백그라운드 워커 분리(비동기 신호 처리), 멀티자산 신호 발행(stocks/crypto/forex/options/futures) + 실시간 PnL/리더보드, 카피트레이딩(원클릭 포지션 미러링)
- **우리 프로젝트**: **무관** → `없음`
  - FastAPI 신호-매매 분리·리더보드·카피트레이딩 플랫폼 레이어로, 우리는 비동기 propose→apply(orchestrator.py)로 이미 분리됨. 카피트레이딩/리더보드는 우리 범위(단일 테스트넷 봇) 밖이고 신호품질 알고리즘 기여는 없음. · FastAPI 백엔드 + background worker로 신호생성을 매매루프와 분리한 구조가, 우리의 비동기 LLM 제안 파이프라인(propose→stale-drop→apply)과 대시보드/리더보드 설계에 참조 가치. 페이퍼 전용 운영 철학이 우리 정책(실거래 차단)과 정합. 신호 품질 자체 알고리즘보다 '에이전트 운영 플랫폼' 레퍼런스로 봄.

### 4. [HKUDS/Vibe-Trading](https://github.com/HKUDS/Vibe-Trading) — ~12k ✅
- **분류**: framework
- **한줄**: 자연어 프롬프트 → 데이터로딩 → 전략코드 생성 → 백테스트 → 산출물(리포트/Pine/MT5)까지 5단 파이프라인 리서치 워크스페이스.
- **핵심 기법**: 7개 pluggable 데이터소스(CCXT/OKX/yfinance 등) 자동 폴백 체인, 452개 사전구축 알파(Alpha Zoo, 4개 팩터 라이브러리) — 팩터 결합 풀, 멀티자산 백테스트 엔진 7종(equities/futures/crypto/fx/options), persistent cross-session memory + self-evolving skills(CRUD) + 5층 컨텍스트 압축, 멀티에이전트 swarm(투자위원회/퀀트데스크/리스크팀) + reproducible run card(툴 트레이스·인용), Shadow Account: 개인 매매저널에서 행동규칙 추출해 실성과와 비교
- **우리 프로젝트**: **적용가능** → `engine/learn/ai_native/self_evolution.py (derive_persona/weapon/trigger_deltas), engine/learn/review/shadow_runner.py, engine/observe/analysis/engine_eligibility.py`
  - self-evolving skills·Shadow Account는 self_evolution.py·shadow_runner.py로 이미 대응(grep 확인)이나, Alpha Zoo 팩터 결합 + cross-session vector memory + reproducible run card(툴트레이스+인용)는 미보유 — eligibility_map alpha combination 보강 + attribution 추적성 강화의 진짜 새 재료. 통째 도입 금지·패턴만. · self-evolving skills + cross-session memory + Shadow Account가 우리 self_evolution/engine_profile 학습루프 및 shadow_runner(차단기회 forward net-R 계측)와 개념적으로 정확히 대응 — 비교 설계 가치가 매우 높음. Alpha Zoo의 팩터 결합은 우리 eligibility_map/alpha combination 프레임워크 참조. reproducible run card(툴 트레이스+인용)는 우리 attribution 추적성 강화 아이디어. 단 코드규모 크고 리서치 지향이라 통째 도입 금지, 패턴만 차용.

### 5. [Xtra-Computing/CryptoTrade](https://github.com/Xtra-Computing/CryptoTrade) — ~160 ✅
- **분류**: paper-impl
- **한줄**: [EMNLP 2024] 온체인+오프체인 데이터와 reflection으로 제로샷 크립토 트레이딩을 안내하는 reflective LLM 에이전트 논문 구현.
- **핵심 기법**: Reflection 메커니즘: 직전 매매 결과를 분석해 다음 결정 보정(단일스텝 추론 넘어 자기피드백), 역할 분업 프롬프트: on-chain analyst / news analyst / reflection analyst / trader, 온체인 데이터(트랜잭션 통계·gas·네트워크 활동) + 오프체인(뉴스 센티먼트) + 기술지표(MACD) 통합, trader가 모든 리포트를 -1~1 정규화 confidence score로 합성(매수/매도 강도), ROI/Sharpe/일수익 백테스트 추적
- **우리 프로젝트**: **적용가능** → `engine/learn/review/response_log.py (load_recent_responses:122), engine/learn/ai_native/orchestrator.py (history 배선:44/148)`
  - Reflection(직전 결과로 다음 결정 보정)은 우리 load_recent_responses→orchestrator history 슬롯과 1:1(grep 실확인). 단 EMNLP2024 논문 출처라 lookahead/백테 방법론·-1~1 confidence 정규화 합성이 명시 — 우리 0-A lookahead 검증·conviction 점수화 정당화의 학술 인용 근거로 새 가치(코드 아닌 방법론 차용). · Reflection(직전 결정 결과로 다음 결정 보정)이 우리가 막 배선한 결정-피드백 작업기억(LLMReviewRequest.history, load_recent_responses)과 정확히 같은 메커니즘 — 논문 레벨 정당화 근거로 직접 인용 가능. -1~1 confidence 정규화 합성 방식이 우리 conviction 점수화와 비교 가치. 학술 출처라 lookahead/백테 방법론이 명시돼 우리 학습루프 lookahead 검증(0-A) 참조에 적합.

### 6. [LLMQuant/awesome-trading-agents](https://github.com/LLMQuant/awesome-trading-agents) — ~220 ✅
- **분류**: awesome-list
- **한줄**: LLM 기반 트레이딩 에이전트·MCP 서버·에이전트 스킬을 큐레이션한 application-layer awesome 리스트(클래식 퀀트/RL 제외).
- **핵심 기법**: Agents/MCPs/Skills 3계층 분류 — 시장데이터·실행·분석을 에이전트에 연결하는 MCP 서버 목록, Claude Code용 재사용 trading skill 세트(tradermonty/claude-trading-skills, finance-skills) 큐레이션, 공식 Alpaca MCP, financial-datasets MCP(US equity+crypto fundamentals) 등 데이터 연결 레퍼런스
- **우리 프로젝트**: **적용가능** → `없음 (.claude/agents/*, .mcp.json 연계)`
  - 우리가 Claude Code(.claude/agents 11역할)+MCP로 운영 중이라(grep .claude/agents/* 확인), Claude용 trading skill·신규 데이터소스 MCP 목록은 named agent/도구레이어 확장 + funding/OI/LSR/CVD 클라이언트 보강 후보 탐색의 직접 재료. application-layer만이라 노이즈 적음. · 우리가 Claude Code 환경(.claude/agents, MCP)으로 운영 중이라, Claude용 trading skill + MCP 서버 목록은 우리 named agent/도구 레이어 확장에 직접적인 재료. application-layer만 모아 노이즈가 적음. 신규 데이터소스 MCP 발굴 진입점으로 유용(우리 funding/OI/LSR/CVD 클라이언트 보강 후보 탐색).

### 7. [chain-ml/alphaswarm](https://github.com/chain-ml/alphaswarm) — ~95 ✅
- **분류**: agent-template
- **한줄**: 자연어 트레이딩 전략을 해석해 실시간 신호 분석 후 자율 실행하는 LLM 에이전트 스타터킷(멀티체인 DEX).
- **핵심 기법**: agentic 추론: 도구 선택·체이닝으로 multi-step 분석 + 동적 Python 코드 실행, 비정형 신호를 자연어 전략으로 처리(unstructured signal → 의사결정), 확장형 plugin 시스템(데이터소스/전략/에이전트 능력), 이중 실행모드: Telegram 알림 vs 자율 매매 — 우리의 알림/실행 분리와 동일 패턴, Claude 기본 + OpenAI/LiteLLM 멀티프로바이더
- **우리 프로젝트**: **부분보유** → `engine/infra/notify/telegram.py·telegram_bot.py + engine/execute/execution/binance_virtual.py (알림/실행 분리)`
  - Telegram 알림 vs 자율실행 분리·plugin 전략 모듈화는 우리 telegram notifier + testnet executor 분리와 정합(CLAUDE.md §3 확인). 도구 체이닝 agentic 추론만 부분 차용 가치 — 단 온체인 DEX 실거래 실행부는 정책상(실거래 차단) 제외. · Telegram 알림 모드 vs 자율 실행 모드 분리가 우리 텔레그램 알림+테스트넷 실행 분리 구조와 정확히 대응. plugin 시스템으로 전략/도구를 모듈화한 방식이, 우리가 진행 중인 '엔진 모듈 분리·개별 토글'(project_method_fixed_modular_restructure) 재설계와 정합. 단 온체인 DEX 실행 중심이라 실행부는 미적용(정책상 제외), 에이전트 도구체이닝 아키텍처만 차용.

### 8. [qrak/LLM_trader](https://github.com/qrak/LLM_trader) — ~70 ✅
- **분류**: framework
- **한줄**: 멀티모달 LLM 차트 비전 분석 + 메모리증강 추론 + 페이퍼 전용으로 동작하는 자율 크립토 트레이딩 봇.
- **핵심 기법**: Vision AI: 4K 캔들차트 PNG 생성 → 멀티모달 LLM(Gemini Flash)으로 시각 패턴 인식, 메모리증강 추론: ChromaDB 벡터스토어에 과거 결과 저장 → 현재 시장과 유사도 검색해 프롬프트에 주입 + reflection 엔진이 종료 트레이드에서 규칙 합성, 40+ 기술지표(SMA/RSI/ADX/볼륨) 전용 Technical Calculator, 동적 SL/TP 스케일링 + 최소 1.5 R:R 강제 + 포지션사이징 제약, guard 파이프라인: 심볼 화이트리스트/최대 포지션/쿨다운 체크, CCXT 마켓데이터 + 페이퍼 전용(실거래 미구현)
- **우리 프로젝트**: **적용가능** → `engine/learn/review/response_log.py (history 최근N건만), engine/decide/signal/seq_quality.py (1.5 R:R), engine/risk/risk/duplicate_position_guard.py`
  - 최소1.5R:R(seq_quality.py)·guard 파이프라인(duplicate_guard·kill_switch)·페이퍼전용은 이미 대응. 그러나 (1)ChromaDB 유사도 기반 과거사례 검색 주입(우리 history는 시간순 최근N건뿐·시장유사도 검색 부재, grep로 vector/chromadb 0건 확인), (2)멀티모달 차트-비전 LLM 진입분석(우리 render_trade_charts.py mplfinance PNG는 daily-retro 사후용·LLM 진입미투입, ai_native vision 0건)은 진짜 새 축. · 여러 설계가 우리 봇과 거의 1:1: (1) 유사도 기반 과거사례 검색 주입 = 우리 history 작업기억(load_recent_responses)의 진화형, (2) reflection이 종료 트레이드에서 규칙 합성 = 우리 mistake_ledger/self_evolution, (3) 최소 1.5 R:R 강제 = 우리 SEQ R:R 게이트, (4) guard 파이프라인(심볼 화이트리스트/쿨다운) = 우리 risk_engine/duplicate_guard, (5) 페이퍼 전용 = 정책 정합. 별 적지만(약 70) 코드 패턴 밀도가 높아 구현 디테일 차용 가치 큼. 차트 비전 분석은 우리에 없는 신규 축.

### 9. [Tom-roujiang/Awesome-LLM-Quantitative-Trading-Papers](https://github.com/Tom-roujiang/Awesome-LLM-Quantitative-Trading-Papers) — ~160 ✅
- **분류**: awesome-list
- **한줄**: LLM 기반 퀀트 트레이딩 논문을 8개 섹션(트레이딩에이전트/벤치마크/Arena/post-training/팩터마이닝 등)으로 큐레이션한 리스트.
- **핵심 기법**: Trading Agents 섹션: QuantAgent(HFT 멀티에이전트), AlphaCrafter(cross-sectional 멀티에이전트), Trade in Minutes(rationality-driven agentic), TradeTrap: LLM 트레이딩 에이전트의 신뢰성·faithfulness 비판적 검증(맹점 점검), Arena(live evaluation), Financial Benchmarks 섹션으로 평가 방법론 정리, Factor Mining/Forecasting 논문으로 신호생성 이론 보강
- **우리 프로젝트**: **적용가능** → `engine/learn/review/confidence_calibration.py, engine/learn/review/shadow_runner.py, scripts/analyze_eligibility_cohort.py`
  - 이론·평가 방법론 공급원. TradeTrap(LLM 에이전트 신뢰성·faithfulness 비판)은 우리 conviction AUC0.49 변별0 / LLM 환각 sanitize clamp 설계의 학술근거, Arena/benchmark는 shadow_runner forward·cohort n≥30 게이트(grep 확인)를 학술표준과 대조 — enforce 전 정당화 인용처로 새 가치. · 구현이 아닌 이론·평가 방법론 공급원. 특히 TradeTrap(LLM 에이전트 신뢰성 비판)은 우리 conviction 변별 0 / LLM 환각 클램프 설계의 학술 근거. Arena/benchmark 섹션은 우리 shadow_runner forward 평가·cohort 게이트(n≥30) 설계를 학술 표준과 대조하는 데 유용. enforce 전 정당화 근거 인용처로 활용.

### 10. [AI4Finance-Foundation/FinRL](https://github.com/AI4Finance-Foundation/FinRL) — ~12k ✅
- **분류**: library
- **한줄**: 금융 강화학습(DRL) 최초의 오픈소스 프레임워크 — 3계층 모듈 구조로 포트폴리오/크립토/HFT 태스크 벤치마크 제공.
- **핵심 기법**: 3계층 아키텍처(market environments / DRL agents / applications) 모듈 분리, SOTA DRL 알고리즘 + 공통 reward 함수 구현, 시장 마찰(market friction)·유동성·리스크회피 등 트레이딩 제약을 환경에 내장, 멀티 시간granularity 히스토리/라이브 API 환경 시뮬레이션, crypto trading·portfolio allocation 벤치마크 태스크
- **우리 프로젝트**: **부분보유** → `engine/execute/execution/cost_model.py (왕복비용 SSOT), engine/learn/review/position_reconstructor.py (net-R SSOT), engine/execute/execution/slippage_model.py`
  - reward에 market friction/fee/slippage 내장은 cost_model.py·slippage_model.py·net-R reconstructor로 이미 정석 보유(grep 확인). 3계층 모듈분리(env/agent/app)는 우리 진행중 관찰/진입/관리 분리(project_pipeline_restructure_plan)의 검증된 참조 아키텍처 — RL 자체는 미채택(LLM 노선), reward설계+계층패턴만. · LLM은 아니지만(RL) 두 가지로 유용: (1) reward 함수에 market friction/유동성/리스크회피를 내장하는 설계가 우리 net-R 기반 학습(fee-drag·slippage 반영)의 정석 — 우리 reconstructor net-R SSOT 보강 참조, (2) 3계층 모듈 분리(env/agent/app)가 우리 진행 중 모듈화 재설계(관찰/진입/관리 분리)의 검증된 레퍼런스 아키텍처. 직접 통합보다 reward 설계+계층 분리 패턴 차용.

### 11. [auronsun/TradingAgents-crypto](https://github.com/auronsun/TradingAgents-crypto) — ~8 (low traction) ✅
- **분류**: agent-template
- **한줄**: TradingAgents를 크립토 전용으로 포크 — CoinGecko/CryptoCompare/온체인 데이터와 24/7 운영, 토크노믹스 에이전트 추가.
- **핵심 기법**: 크립토 데이터소스 통합(CoinGecko 실시간가, CryptoCompare 히스토리·소셜, 온체인 메트릭), 토크노믹스 분석 에이전트 + 체인 분석 에이전트 추가, 24/7 연속시장 대응(전통시장 세션 가정 제거), 크립토 변동성 맞춤 volatility management + 포트폴리오 리밸런싱, 멀티거래소 교차 분석
- **우리 프로젝트**: **부분보유** → `engine/observe/scanner/taker_flow_client.py, cvd_accumulator.py, deribit_skew_client.py, binance_live_client.py (funding/OI/LSR)`
  - 24/7·온체인·토크노믹스 크립토 적응은 우리 funding/OI/LSR/taker/CVD/max_pain 클라이언트(grep로 7파일 확인)가 이미 크립토-네이티브 대응. 멀티에이전트 분석가 노출 설계 아이디어만 부분 참고 가치 — 단 별≈8 트랙션 미미·코드신뢰성 낮아 구현은 원본 TradingAgents 기준 권장(수집노트와 일치). · TradingAgents 멀티에이전트 구조를 크립토에 어떻게 적응시키는지(24/7·온체인·토크노믹스)를 보여주는 직접 레퍼런스 — 우리가 funding/OI/LSR/CVD/max_pain 클라이언트를 에이전트 분석가로 노출할 때 역할 분업 설계 참고. 단 별 매우 적음(약 8)·트랙션 미미 → 코드 신뢰성 낮으니 '적응 패턴 아이디어'로만 보고 구현은 원본 TradingAgents 기준 권장.

## 🔗 우리 프로젝트(CRYPTO_PROJECT) 매핑

| # | 자료 | 판정 | 우리 모듈 | 근거 |
|---|---|---|---|---|
| 1 | TauricResearch/TradingAgents | 부분보유 | `engine/learn/ai_native/llm_reviewer.py (dual_review:322, conservative_action_on_disagreement:54), engine/learn/ai_native/llm_client.py (LLMProvider OLLAMA/GEMINI, ModelRole), engine/learn/ai_native/orchestrator.py (stale-drop/proposal 파이프라인)` | 멀티프로바이더 추상화·구조화출력·decision logging·역할분업 LLM·장애복구(stale-drop 15s + price-drift cap)는 grep로 실재 확인(llm_client.py LLMProvider, orchestrator.py _proposal_max_age_sec). Bull/Bear 디베이트→RiskManager 승인 패턴만 dual_review가 경량 대응 — 다단 토론 구조는 미보유(우리 단일 ollama 포화 project_llm_saturation 고려 선별). |
| 2 | virattt/ai-hedge-fund | 부분보유 | `engine/observe/analysis/market_bias/aggregator.py (COMPONENT_WEIGHTS 가중집계), engine/observe/analysis/engine_eligibility.py (조건별 net-R 포켓), engine/infra/backtest/simulator.py` | 페르소나=서로 다른 판단 프라이어 결합은 market_bias/aggregator.py COMPONENT_WEIGHTS 가중평균 + engine_eligibility.py(엔진×조건 net-R)가 구조적으로 대응(grep 확인). Risk→Portfolio 2단 게이트도 risk_engine/gate_policy 보유. '투자자 페르소나'라는 명시적 프라이어 라벨링은 미보유 — conviction 변별 0 반면교사 가치만. |
| 3 | HKUDS/AI-Trader | 무관 | `없음` | FastAPI 신호-매매 분리·리더보드·카피트레이딩 플랫폼 레이어로, 우리는 비동기 propose→apply(orchestrator.py)로 이미 분리됨. 카피트레이딩/리더보드는 우리 범위(단일 테스트넷 봇) 밖이고 신호품질 알고리즘 기여는 없음. |
| 4 | HKUDS/Vibe-Trading | 적용가능 | `engine/learn/ai_native/self_evolution.py (derive_persona/weapon/trigger_deltas), engine/learn/review/shadow_runner.py, engine/observe/analysis/engine_eligibility.py` | self-evolving skills·Shadow Account는 self_evolution.py·shadow_runner.py로 이미 대응(grep 확인)이나, Alpha Zoo 팩터 결합 + cross-session vector memory + reproducible run card(툴트레이스+인용)는 미보유 — eligibility_map alpha combination 보강 + attribution 추적성 강화의 진짜 새 재료. 통째 도입 금지·패턴만. |
| 5 | Xtra-Computing/CryptoTrade | 적용가능 | `engine/learn/review/response_log.py (load_recent_responses:122), engine/learn/ai_native/orchestrator.py (history 배선:44/148)` | Reflection(직전 결과로 다음 결정 보정)은 우리 load_recent_responses→orchestrator history 슬롯과 1:1(grep 실확인). 단 EMNLP2024 논문 출처라 lookahead/백테 방법론·-1~1 confidence 정규화 합성이 명시 — 우리 0-A lookahead 검증·conviction 점수화 정당화의 학술 인용 근거로 새 가치(코드 아닌 방법론 차용). |
| 6 | LLMQuant/awesome-trading-agents | 적용가능 | `없음 (.claude/agents/*, .mcp.json 연계)` | 우리가 Claude Code(.claude/agents 11역할)+MCP로 운영 중이라(grep .claude/agents/* 확인), Claude용 trading skill·신규 데이터소스 MCP 목록은 named agent/도구레이어 확장 + funding/OI/LSR/CVD 클라이언트 보강 후보 탐색의 직접 재료. application-layer만이라 노이즈 적음. |
| 7 | chain-ml/alphaswarm | 부분보유 | `engine/infra/notify/telegram.py·telegram_bot.py + engine/execute/execution/binance_virtual.py (알림/실행 분리)` | Telegram 알림 vs 자율실행 분리·plugin 전략 모듈화는 우리 telegram notifier + testnet executor 분리와 정합(CLAUDE.md §3 확인). 도구 체이닝 agentic 추론만 부분 차용 가치 — 단 온체인 DEX 실거래 실행부는 정책상(실거래 차단) 제외. |
| 8 | qrak/LLM_trader | 적용가능 | `engine/learn/review/response_log.py (history 최근N건만), engine/decide/signal/seq_quality.py (1.5 R:R), engine/risk/risk/duplicate_position_guard.py` | 최소1.5R:R(seq_quality.py)·guard 파이프라인(duplicate_guard·kill_switch)·페이퍼전용은 이미 대응. 그러나 (1)ChromaDB 유사도 기반 과거사례 검색 주입(우리 history는 시간순 최근N건뿐·시장유사도 검색 부재, grep로 vector/chromadb 0건 확인), (2)멀티모달 차트-비전 LLM 진입분석(우리 render_trade_charts.py mplfinance PNG는 daily-retro 사후용·LLM 진입미투입, ai_native vision 0건)은 진짜 새 축. |
| 9 | Tom-roujiang/Awesome-LLM-Quantitative-Trading-Papers | 적용가능 | `engine/learn/review/confidence_calibration.py, engine/learn/review/shadow_runner.py, scripts/analyze_eligibility_cohort.py` | 이론·평가 방법론 공급원. TradeTrap(LLM 에이전트 신뢰성·faithfulness 비판)은 우리 conviction AUC0.49 변별0 / LLM 환각 sanitize clamp 설계의 학술근거, Arena/benchmark는 shadow_runner forward·cohort n≥30 게이트(grep 확인)를 학술표준과 대조 — enforce 전 정당화 인용처로 새 가치. |
| 10 | AI4Finance-Foundation/FinRL | 부분보유 | `engine/execute/execution/cost_model.py (왕복비용 SSOT), engine/learn/review/position_reconstructor.py (net-R SSOT), engine/execute/execution/slippage_model.py` | reward에 market friction/fee/slippage 내장은 cost_model.py·slippage_model.py·net-R reconstructor로 이미 정석 보유(grep 확인). 3계층 모듈분리(env/agent/app)는 우리 진행중 관찰/진입/관리 분리(project_pipeline_restructure_plan)의 검증된 참조 아키텍처 — RL 자체는 미채택(LLM 노선), reward설계+계층패턴만. |
| 11 | auronsun/TradingAgents-crypto | 부분보유 | `engine/observe/scanner/taker_flow_client.py, cvd_accumulator.py, deribit_skew_client.py, binance_live_client.py (funding/OI/LSR)` | 24/7·온체인·토크노믹스 크립토 적응은 우리 funding/OI/LSR/taker/CVD/max_pain 클라이언트(grep로 7파일 확인)가 이미 크립토-네이티브 대응. 멀티에이전트 분석가 노출 설계 아이디어만 부분 참고 가치 — 단 별≈8 트랙션 미미·코드신뢰성 낮아 구현은 원본 TradingAgents 기준 권장(수집노트와 일치). |

## 📝 메모
- **진짜 새 축 3가지(통째 도입 금지·패턴만 차용)**: (1) 유사도 기반 과거사례 검색 주입(ChromaDB/vector — qrak/LLM_trader, Vibe-Trading cross-session memory) — 우리 history는 시간순 최근 N건뿐, 시장 유사도 검색 부재(grep vector/chromadb 0건). (2) 멀티모달 차트-비전 LLM 진입분석 — 우리 차트 PNG(render_trade_charts.py mplfinance)는 daily-retro 사후 렌더 전용, LLM 진입판단 미투입(ai_native vision 0건). (3) reflection/lookahead 방법론·신뢰성 비판(CryptoTrade EMNLP 2024, TradeTrap) — conviction AUC≈0.49 변별0·enforce 전 cohort 게이트(n≥30) 정당화의 학술 인용 근거.
- **이미보유/부분보유(비교설계용)**: 멀티프로바이더·dual_review·self_evolution·weighted_aggregator·reflection history·propose→stale-drop→apply 파이프라인·cost/slippage net-R·funding/OI/LSR/CVD 클라이언트는 grep로 대응 파일 실재 확인 — 대형 프레임워크 통째 도입 불필요·금지.
- **주의(낮은 신뢰성)**: auronsun/TradingAgents-crypto는 별≈8·트랙션 미미로 코드 신뢰성 낮음 → '적응 패턴 아이디어'로만 보고 구현은 원본 TradingAgents 기준 권장.
- **정책 정합**: HKUDS/AI-Trader·qrak/LLM_trader는 페이퍼 전용 운영 철학이 우리 실거래 차단 정책과 정합. chain-ml/alphaswarm의 온체인 DEX 실거래 실행부는 정책상 제외(알림/도구체이닝 아키텍처만 차용).
- **연계 메모 키**: project_llm_saturation(단일 ollama 포화), project_method_fixed_modular_restructure(엔진 모듈 분리), project_pipeline_restructure_plan(관찰/진입/관리 분리), project_conviction_uninformative(AUC 0.49 변별0).
- 전 자료 verified=true(미검증 항목 없음).
