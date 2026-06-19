---
material: MAT-0001
title: GitHub 크립토 매매 자료 수집 (9주제·29 적용가능)
source_type: research
origin: self
target_modules: [engine/learning, engine/risk/risk, engine/execute/execution, engine/observe/analysis, engine/decide/scenario]
target_systems: []
classification: idea-source
derived_ideas: []
derived_backlog: []
status: mined
source_path: aibrain/research/github_2026-06-14/README.md (§주제교차)
created: 2026-06-14
updated: 2026-06-14
---

# GitHub 크립토 매매 자료 — 모듈 매핑 (§주제교차)

## 무엇인가
9개 주제 GitHub 자료를 우리 미해결 갭(conviction 변별0·상관추정0·생각↔주문 단절·confluence zone)에 매핑한 차용 후보집. 원문 §주제교차 A~F.

## 타깃 매핑 — 어떤 모듈에 무엇
| 후보 | 타깃 모듈 | 적용 아이디어 | 비고 |
|---|---|---|---|
| A 증거결합/conviction 정직화 | engine/learning · engine/decide/scenario | TradingAgents 디베이트·LLM_trader Reflection·MonteCarlo null-test → **ThesisBuilder**(의미론만, LLM머신X) | codex_required §6 |
| B 포트폴리오 상관 | engine/risk/risk | PyPortfolioOpt covariance-shrinkage/HRP·KellyPortfolio 다변량·quantstats CVaR | Phase4+ |
| C 체결 미시구조 | engine/execute/execution | hftbacktest 큐체결확률·microprice·Avellaneda-Stoikov imbalance→reservation | maker, codex_required |
| D 오더플로우 zone | engine/observe/analysis · engine/decide/scenario | footprint/HVN 체결량 클러스터링 → confluence_zone_map | Phase3 |
| E backtest↔live 결정론 | engine/execute/execution(아키텍처) | nautilus event-bus 패리티(의미론만) | 재설계 전체 |
| F HMM "진입만막고청산허용" 등 | engine/observe/regime · engine/execute/execution | carve-out 철학(1-1/F3 이미 적용)·denoising·changepoint·talipp O(1) | 산발 |

## 차용 가능/금지 (정직)
- 가능: 패턴/의미론만(디베이트 구조·reflection·footprint·shrinkage·event-bus 패리티).
- 금지(정책/도메인 밖): 실거래/mainnet 발주·마틴게일 그리드·MM봇 코어·프레임워크 통째도입. 외부 임계는 코드 독해 후만(0-A).

## 관련
- 원천: aibrain/research/github_2026-06-14/ (10 토픽파일 + README §주제교차)
- 적용 계획: `pipeline/improvements/SYSTEM_REBUILD_EXECUTION_PLAN.md` §9 (차용 매핑) — A→Phase1.5 ThesisBuilder 우선.
