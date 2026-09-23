> ✅ **2026-09-23 답변(lead)**: 12개 질문의 답과 Conflict Matrix·Missing Contract·Complexity Audit = `docs/research/2026-09-23-scenario-first-v3/01_conflict_matrix_and_answers.md`. canonical merge 결과 = `STRATEGY.md` v3 · `ARCHITECTURE.md` v3 · `PLAN.md`(D08 검수 대기).

# CLAUDE — Crypto Master Design 최종 검토 요청

> 2026-09-23 GPT 통합 설계 이후 Claude 검토용
> 목적: 새 기능을 즉시 구현하는 것이 아니라, 최종 설계의 충돌·누락·과설계·성능 병목을 먼저 반증한다.

## 읽기 순서

1. CRYPTO_FINAL_DESIGN_VNEXT.md
2. SCENARIO_FIRST_MASTER_SPEC.md
3. STRATEGY.md
4. ARCHITECTURE.md
5. PLAN.md
6. AGENTS.md
7. C:/Users/ddolm/orca/crypto-scenario-v1/research/fast_ab
8. 현행 00_auto_trade 실제 call path

## GPT 통합본의 핵심 목표

Public data
→ Facts
→ Interpretation
→ competing Living Scenarios
→ Strategy Package Matching
→ SCOUT / CONFIRMATION / CONVICTION
→ shared capital / deterministic risk
→ shadow execution
→ TradeCampaign
→ replay / research

Production trading semantics는 최종적으로 Rust 단독 소유.
Python은 research / ETL / Golden migration oracle / model training.
Desk는 Svelte + Axum read-only projection.
실제 주문·서명·private endpoint capability는 현재 저장소에서 계속 금지.

## Claude가 먼저 답할 것

1. Scenario-first 책임과 기존 HypothesisSet/ScenarioCandidate가 정확히 어디서 중복되는가?
2. 목표 Rust crate 경계 중 합쳐야 더 단순해지는 부분은 무엇인가?
3. EventEnvelope/PIT/watermark/orderbook resync에서 빠진 correctness contract가 있는가?
4. Capability Registry가 BTC/ETH 옵션과 SOL/XRP/BNB 결손을 올바르게 격리하는가?
5. Strategy Package가 기존 19 weapon/5 family/C-E1 의미를 보존하는가?
6. Scenario revision과 Position Manager 사이의 단일 ownership을 어떻게 고정할 것인가?
7. shared capital + staged entry가 기존 campaign/accounting semantics와 충돌하는 지점은?
8. Shadow execution 3-arm이 maker/taker/partial/adverse selection을 검증하기 충분한가?
9. Fast Research Plane을 영구 두 번째 engine으로 만들지 않고 canonical Rust로 흡수하는 최단 경로는?
10. Python Golden oracle를 언제 authority 0으로 내릴 수 있는가?
11. Platform-100 ladder에서 빠진 fault/recovery/ops gate가 있는가?
12. 같은 invariant를 더 적은 프로세스·crate·저장소로 지킬 수 있는 곳은 어디인가?

## 검토 형식

P0: 미래누출 / 회계 / 권한 / 복구 / 의미론 위반
P1: CRYPTO_SHADOW_COMPLETE blocker
P2: 성능 / 유지보수 / 관측성
R: 경제적·알파 연구 개선

각 finding:
- 근거 file/path
- 왜 문제인지
- 영향 contract
- 최소 수정안
- 대안
- 검증 방법

바로 대량 구현하지 말고 먼저 Conflict Matrix + Missing Contract + Complexity Audit를 제시한다.
그 뒤 GPT 통합본을 더 발전시킬 patch와 canonical STRATEGY/ARCHITECTURE/PLAN merge안을 제안한다.

## 바꾸지 말아야 할 owner 방향

- C-E1 LAB 직접 수정 금지
- paid source core dependency 금지
- actual order/signature/private capability 금지
- scenario-first 목표 유지
- score를 calibration 없이 probability로 부르지 않기
- observed/reconstructed/modelled/estimated 분리
- parity 전 Fast Plane 경제 결과 승격 금지
