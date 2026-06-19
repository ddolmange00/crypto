---
type: reference-index
title: "GitHub 크립토 매매 자료 수집 (2026-06-14)"
collection: github-2026-06-14
updated: 2026-06-14
source: "GitHub WebSearch+WebFetch 수집·검증 + 우리코드 grep 교차매핑 (Claude 멀티에이전트 워크플로)"
tags: [research/github, index]
topics: 9
resources_total: 93
applicable_total: 29
---

# 📚 GitHub 크립토 매매 자료 수집 — 2026-06-14

> **무엇**: 차트분석·매매알고리즘·포지션관리·AI에이전트·진입실행·시나리오/레짐·시장분석·백테스트·강화학습 9개 주제로 GitHub의 핫한 저장소·awesome-list·논문구현 **93건**을 수집했다.
> **어떻게**: 주제별로 (① WebSearch 3~6회 → ② 후보 GitHub 페이지 WebFetch 실재검증 → ③ 우리 코드베이스 grep 교차매핑 → ④ 정리작성) 4단계를 27개 에이전트가 병렬 수행. **환각 금지(0-A/0-D)** — 별수·저장소명은 fetch로 확인, 우리 모듈 매핑은 실제 grep 근거.
> **핵심 관점(선례 `[[external_extractions_2026-06-06]]` 계승)**: 자료를 덤프하지 않고 **우리 실제 코드에 매핑**한다 — `적용가능`(없는 새 아이디어) / `이미보유` / `부분보유` / `무관`(범위·정책 밖) / `검토필요`. 대부분은 우리가 이미 손으로 구축했고, **진짜 새로운 것만 훔칠 가치**가 있다.

---

## 📑 주제별 목차

| # | 주제 | 자료 | 적용가능 | 대표 1순위 | 파일 |
|---|---|---|---|---|---|
| 01 | 차트분석 (지표·캔들·패턴인식) | 10 | 2 | neurotrader888/TechnicalAnalysisAutomation | [[01_chart_analysis]] |
| 02 | 매매 알고리즘·전략 | 12 | 4 | je-suis-tm/quant-trading · kieranjwood/trading-momentum-transformer | [[02_trading_algorithms]] |
| 03 | 포지션 관리 (리스크·사이징·TP/SL) | 11 | 3 | robertmartin8/PyPortfolioOpt · ranaroussi/quantstats | [[03_position_management]] |
| 04 | AI 에이전트·LLM 트레이딩 | 11 | 4 | qrak/LLM_trader · Xtra-Computing/CryptoTrade | [[04_ai_agent_prompts]] |
| 05 | 진입 관리·주문 실행 | 9 | 3 | nkaz001/hftbacktest · mansoor-mamnoon/limit-order-book | [[05_entry_execution]] |
| 06 | 시나리오·시장 레짐 | 10 | 2 | qrak/LLM_trader · QuantStart HMM RegimeHMMRiskManager | [[06_scenario_regime]] |
| 07 | 시장 분석 (온체인·오더플로우·펀딩) | 10 | 4 | focus1691/orderflow · ProsusAI/finBERT | [[07_market_analysis]] |
| 08 | 백테스팅·봇 프레임워크 | 10 | 3 | jesse-ai/jesse · nautechsystems/nautilus_trader | [[08_backtest_frameworks]] |
| 09 | 강화학습·ML 트레이딩 | 10 | 4 | TauricResearch/TradingAgents · AI4Finance/FinGPT | [[09_rl_ml_trading]] |

**합계**: 자료 93건 · 적용가능 29 · 이미보유/부분보유 다수(우리 시스템이 이미 폭넓음을 재확인).

---

## 🎯 주제 교차 — 가장 임팩트 큰 차용 후보 (우리 미해결 문제 매핑)

> 9개 주제에 흩어진 `적용가능` 29건을 **우리가 이미 알고 있는 약점**(메모리: `conviction 변별≈0`, `상관추정 0건`, `생각↔주문 단절`, `confluence zone`)에 묶었다. 여러 주제의 자료가 **같은 갭**을 가리킨다 = 그게 진짜 레버리지다.

### A. 증거결합·conviction 정직화 — `conviction AUC≈0.49(변별력 0)` 직격
우리 `weighted_aggregator`는 단순 가중합이고 conviction이 net-R을 변별 못함. **4개 주제가 같은 처방을 가리킴**:
- **TauricResearch/TradingAgents**(09) — Bull/Bear **구조적 디베이트**로 증거 결합 → 단순 가중합 대체 설계.
- **qrak/LLM_trader**(04·06) — LLM 자기평가를 **결정론 지표로 반증(falsification)** + N거래마다 규칙 합성하는 **Reflection Engine** + **ChromaDB 거래경험 메모리**.
- **Xtra-Computing/CryptoTrade · TradeTrap 논문**(04) — reflection/lookahead 방법론 + LLM 트레이딩 신뢰성 비판 → enforce 전 cohort 게이트(n≥30) 정당화의 **학술 인용 근거**.
- **vectorbt · jesse**(08) — **Monte Carlo trade-order shuffling / random-signal null-test**로 conviction 과적합을 통계적 유의성으로 검증(코드 전무).
- 연결: `[[project_conviction_uninformative]]`, `[[project_alpha_combination_framework]]`. ⚠️ learning_loop = codex_required(§6 Codex+Quant 둘 다).

### B. 포트폴리오 리스크 일반화 — `block → allocate` (상관추정 0건)
`correlation_guard`는 고상관을 **차단만** 하고, Kelly는 **심볼별 독립**(공분산 항 0), 리스크 메트릭은 PF/MDD/Sharpe까지뿐:
- **robertmartin8/PyPortfolioOpt**(03) — covariance shrinkage(Ledoit-Wolf/OAS)로 **상관추정 안정화** + **HRP 비중배분**(차단을 한 층 위 배분으로).
- **thk3421-models/KellyPortfolio**(03) — **상관 자산 다변량 Kelly** = 상관-인지 사이징 확장(`kelly_sizing.py`, codex_required position_sizing).
- **ranaroussi/quantstats**(03) — **Risk of Ruin·Calmar·Ulcer·CVaR/CDaR**가 engine/ 전무 → net-R cohort 검증 언어 확장(lookahead 무관, 안전).
- **je-suis-tm/quant-trading**(02) — 페어/공적분 z-score **시장중립** 전략 = fade 엔진 −EV 대안.
- 연결: `[[project_alpha_combination_framework]]`(IC√N·유효N 정직화).

### C. 체결 미시구조 — 진입가·슬리피지 정밀화 (codex_required execution)
메이커 진입·fill 모델이 봉-근사 수준:
- **nkaz001/hftbacktest**(05) — **큐포지션 기반 체결확률 모델**(우리 `maker_fill_simulator`는 봉-기반 touch/through 근사 → fill-rate 편향 캘리브레이션 레퍼런스).
- **mansoor-mamnoon/limit-order-book**(05) — **impact-curve / microprice**로 슬리피지 정량(bps), toxic-fill 역선택 진단.
- **Avellaneda-Stoikov-Market-Making**(05) — **order-book imbalance → reservation price → inventory skew**로 maker 진입 limit 동적 skew(현재 `maker_entry.py`는 best_bid/ask 고정, imbalance는 `orderbook.py`에 있으나 진입가 미연결).
- 연결: `[[project_maker_fill_study]]`. ⚠️ broker_adapter/execution = codex_required.

### D. 오더플로우 기반 zone 도출 — confluence_zone 강화
우리 CVD는 **시계열 누적뿐** → 지지/저항을 체결량으로 못 도출:
- **focus1691/orderflow · flowsurface-rs/flowsurface**(07) — **footprint / stacked-imbalance / HVN(가격레벨별 체결량 클러스터링)** → `zone_scenario`·`confluence_zone_map`을 체결량 기반으로.
- **50shadesofgwei/funding-rate-arbitrage**(07) — funding **속도 dr/dt = c·skew** 선행 신호.
- **ProsusAI/finBERT**(07·09) — **LLM 호출 없는 결정적 헤드라인 센티먼트 스칼라**(현 `news_sentiment_gate`는 키워드/regex뿐).
- 연결: `[[project_confluence_zone_design]]`.

### E. backtest↔live 결정론 패리티 — `생각↔주문 단절` 아키텍처 처방
- **nautechsystems/nautilus_trader**(05·08) — **backtest↔live 동일 event-bus 결정론 패리티** = 우리 backtest↔testnet 괴리·시나리오 단절의 정답 아키텍처(통째 도입 아닌 의미론 차용).
- 연결: `[[project_scenario_queue_audit]]`(생각↔주문 단절 8결함).

### F. 단발 신규 기법 (주제 독립)
- **nardew/talipp**(01) — **O(1) 증분 지표**(다심볼·다TF batch 재계산 절감, grep 0건).
- **white07S/TradingPatternScanner**(01) — **가격 디노이징**(Savitzky-Golay/Kalman/wavelet)으로 15m/1h 휩쏘 가짜패턴 감소.
- **kieranjwood/trading-momentum-transformer**(02) — **online changepoint severity score**(`trend_reversal.py`·regime hysteresis 정교화).
- **QuantStart HMM RegimeHMMRiskManager**(06) — "레짐은 **진입만 막고 청산은 항상 허용** + pickle 추론전용 + OOS 분리" = §16-5 DEMOTE(hard→soft) 방향게이트의 정통 근거.

---

## ⛔ 차용 금지 (정책·도메인 밖)

| 항목 | 출처 주제 | 사유 |
|---|---|---|
| 실거래/mainnet 발주 인프라 | 02·05·06·08 다수 | **정책 1** 실거래 완전차단 — 공개 마켓데이터 읽기만 허용 |
| 마틴게일 그리드 DCA(passivbot 등) | 03·05·08 | 물타기 금지 + `duplicate_position_guard` 철학 정면 충돌, 파산선 사수 위반 |
| 스팟 마켓메이킹 전용 봇(hummingbot 코어) | 05·08 | 우리는 방향성 선물 — MM 도메인 밖(단 A-S 공식·imbalance 발상은 C에서 차용) |
| 프레임워크 통째 도입(nautilus/jesse/aat/transitions) | 06·08 | **이중구현·과적합** 함정(`[[feedback_observe_first_abolished]]`·모듈화 방침) — 패턴/의미론만 차용 |

---

## 🔬 방법·한계 (정직)

- **검증 수준**: 자료 대부분 `verified=true`(GitHub 페이지 fetch 확인). 별수는 수집 시점 근사치 — 절대값 아님. ⚠️미검증 표시된 항목은 검색 스니펫 기반이니 채택 전 직접 확인.
- **0-A 준수**: 외부 repo의 임계·파라미터(예 PIP, A-S 감마, denoising 필터 계수)는 README 미공개분이 많음 → **코드 직접 독해 후에만 채택**, 직관 추정 박기 금지.
- **우리코드 매핑 신뢰도**: grep 근거 기반이나 경로 표기 경미한 오차 가능(예 `scenario_queue.py`는 `engine/execute/execution/`). 채택 전 실파일 재확인.
- **백테↔테스트넷 분리**: 백테 기반 제안(vectorbt 스윕 등)은 스윙/고TF 전용, 분/스캘프는 테스트넷 관측 전 보류(`[[feedback_backtest_vs_testnet]]`).
- **다음 단계(제안)**: 위 A~E 중 우선순위는 **A(conviction 정직화)** = 학습루프 근본이라 임팩트 최대. 단 codex_required → Codex/quant 감사 후 착수. 실제 적용은 별도 IMP/AB로 승격.

---

## 🗂️ Dataview (Obsidian)

```dataview
TABLE topic AS "주제", resources_total AS "자료수"
FROM #research/github
WHERE collection = "github-2026-06-14" AND type = "reference"
SORT file.name ASC
```
