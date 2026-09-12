# CRYPTO_PROJECT Task Packet

## Goal

- DX data scenario exposure campaign integration

## Phase Context

- Active Phase: **V2 rebuild — 실행 중.** S01~S05·S07~S09 및 S16 주요 구현, S12 공통 MODEL 측정 배선 반영. 09-10 진입 원본 보존·거래별 근거·Desk5화면 개편과 비용 R 단위 교정 배포 완료. 엔진7298passed/1skipped, Desk/일일복기287passed(서로 다른 두 실행), 후속 UI127passed·실제 화면 검증. 잔여 계약은 중앙 PLAN이 소유한다.
- Immediate next task: **09-11 DOCX·참조 이미지 기반 다음 GOAL 계획 저장 — 구현 미착수.** 다음 명시 GOAL은 [실데이터 Desk·시나리오·익스포저·캠페인 DX00~DX09](01_flow_V3/PLAN.md#desk-exposure-goal)를 실행한다. 첫 단계는 기존 S12 고정 A/B 상태·산출 확인(중복 기동 금지), 이후 데이터·엔진·5화면 및 S06/S10/S11/S12/S13~S18 이월을 의존성대로 처리한다. 유료 원천/키 보유는 미확인, 실제 연결은 별도 증거가 필요하다. 이전 엔진8011/1skip·소비자347 검증은 보존하며 이번 계획 세션의 테스트 결과로 합산하지 않는다. [새 인계](pipeline/results/session_20260911_desk_scenario_exposure.md) · [이전 구현 인계](pipeline/results/session_20260911_algorithm_continuation.md#09-11-세션-종료-인수인계)
- Runtime baseline: `paper-shadow @ mainnet public data` (주문·서명 코드 0)`
- Mainnet/live trading: 영구 차단 — 공개 시장데이터 읽기만 허용

## Target Files

- `00_auto_trade/src/auto_trade/observe/models.py`
- `00_auto_trade/src/auto_trade/scenario/models.py`
- `00_auto_trade/src/auto_trade/risk/models.py`
- `00_auto_trade/src/auto_trade/manage/models.py`
- `00_auto_trade/src/auto_trade/app/bootstrap.py`
- `scripts/ops/crypto_desk.py`
- `scripts/ops/desk/shell.html`

## Impact Scope

- Scopes: `analysis`, `risk`, `runtime`, `scripts`, `unknown`
- Backtest required: `true`
- Safety review required: `true`
- Prompt audit required: `false`

## Required Roles

- Researcher
- Coder
- QA
- Execution/Safety Auditor
- Backtester

## Safety Boundaries

- V3 permits only internal paper-shadow effects over public market data.
- Do not add account/order/signing or testnet/demo execution adapters or fallbacks.
- Do not bypass risk gate, kill switch, duplicate guard, or deterministic clamps.
- Do not edit `.env` values, API keys, credentials, or private tokens.
- Keep stock-side files out of scope unless 대표님 explicitly names them.
- Keep one idea in one final disposition section only.

## Required Checks

- `python3 -m py_compile 00_auto_trade/src/auto_trade/observe/models.py 00_auto_trade/src/auto_trade/scenario/models.py 00_auto_trade/src/auto_trade/risk/models.py 00_auto_trade/src/auto_trade/manage/models.py 00_auto_trade/src/auto_trade/app/bootstrap.py scripts/ops/crypto_desk.py`
- `python3 scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade/observe/models.py 00_auto_trade/src/auto_trade/scenario/models.py 00_auto_trade/src/auto_trade/risk/models.py 00_auto_trade/src/auto_trade/manage/models.py 00_auto_trade/src/auto_trade/app/bootstrap.py scripts/ops/crypto_desk.py scripts/ops/desk/shell.html`
- Run relevant pytest plus backtest/shadow checks for changed signal/risk/execution behavior

## Output Contract

- Save a session result under `pipeline/results/session_YYYYMMDD_HHMM_<topic>.md` for meaningful work.
- Include files inspected, changed files, exact tests, safety checks, Phase impact, applied items, and deferred items.
- Do not mark Phase complete without implementation evidence and passing relevant tests.
