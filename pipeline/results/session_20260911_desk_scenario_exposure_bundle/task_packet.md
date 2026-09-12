# CRYPTO_PROJECT Task Packet

## Goal

- Plan the next GOAL for sourced Desk data, scenario exposure and campaigns without runtime changes

## Phase Context

- Active Phase: **V2 rebuild — 실행 중.** S01~S05·S07~S09 및 S16 주요 구현, S12 공통 MODEL 측정 배선 반영. 09-10 진입 원본 보존·거래별 근거·Desk5화면 개편과 비용 R 단위 교정 배포 완료. 엔진7298passed/1skipped, Desk/일일복기287passed(서로 다른 두 실행), 후속 UI127passed·실제 화면 검증. 잔여 계약은 중앙 PLAN이 소유한다.
- Immediate next task: **09-11 대표님 요청으로 이번 세션 작업 종료·인계**. 청산 snapshot에 이어 펀딩 미래 source 통계 진입 S0를 교정했다. **엔진8011 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**. 다음 세션은 기존 S12 고정7일 A/B 상태·완료 산출 대사부터 재개하며 중복 실행하지 않는다. S11 펀딩 표본 의미/패밀리·FVG·S06/S10·S13~S18은 열린 상태다. [인수인계](pipeline/results/session_20260911_algorithm_continuation.md#09-11-세션-종료-인수인계)
- Runtime baseline: `paper-shadow @ mainnet public data` (주문·서명 코드 0)`
- Mainnet/live trading: 영구 차단 — 공개 시장데이터 읽기만 허용

## Target Files

- `PHASE.md`
- `01_flow_V3/PLAN.md`
- `01_flow_V3/CHECKLIST.md`
- `01_flow_V3/DESIGN_DESK_V2.md`
- `01_flow_V3/01_observe/plan.md`
- `01_flow_V3/04_scenario/plan.md`
- `01_flow_V3/06_risk/plan.md`
- `01_flow_V3/08_manage/plan.md`

## Impact Scope

- Scopes: `docs`
- Backtest required: `false`
- Safety review required: `false`
- Prompt audit required: `false`

## Required Roles

- Researcher
- Documentation Curator

## Safety Boundaries

- V3 permits only internal paper-shadow effects over public market data.
- Do not add account/order/signing or testnet/demo execution adapters or fallbacks.
- Do not bypass risk gate, kill switch, duplicate guard, or deterministic clamps.
- Do not edit `.env` values, API keys, credentials, or private tokens.
- Keep stock-side files out of scope unless 대표님 explicitly names them.
- Keep one idea in one final disposition section only.

## Required Checks


## Output Contract

- Save a session result under `pipeline/results/session_YYYYMMDD_HHMM_<topic>.md` for meaningful work.
- Include files inspected, changed files, exact tests, safety checks, Phase impact, applied items, and deferred items.
- Do not mark Phase complete without implementation evidence and passing relevant tests.
