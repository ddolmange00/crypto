# CRYPTO_PROJECT Task Packet

## Goal

- Preserve immutable entry episode and propagate same-geometry execution declaration withdrawal through prepare, claim, acceptance, residual cancellation and protected fill reconciliation

## Phase Context

- Active Phase: **V2 rebuild — 실행 중.** S01~S05·S07~S09 및 S16 주요 구현, S12 공통 MODEL 측정 배선 반영. 09-10 진입 원본 보존·거래별 근거·Desk5화면 개편과 비용 R 단위 교정 배포 완료. 엔진7298passed/1skipped, Desk/일일복기287passed(서로 다른 두 실행), 후속 UI127passed·실제 화면 검증. 잔여 계약은 중앙 PLAN이 소유한다.
- Immediate next task: **S12 historical maker 노출·경제 비교** → 의존성에 따라 S11·S13~S18 및 S06·S10 잔여. 09-11 S11 typed witness·동일 watermark 관측 개정·물리 seal/PIT·재시작·cache 보완과 S12 chronological maker/부분체결 보호 기능 검증을 반영했다. **엔진7740 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**. 과거3,037틱 MODEL tail의 maker0·효과 미측정 판정은 유지한다. 의미 개정 전달은 제안 단계다. [후속 증거](pipeline/results/session_20260911_algorithm_continuation.md)
- Runtime baseline: `paper-shadow @ mainnet public data` (주문·서명 코드 0)`
- Mainnet/live trading: 영구 차단 — 공개 시장데이터 읽기만 허용

## Target Files

- `00_auto_trade/src/auto_trade/infra/scenario_store.py`
- `00_auto_trade/src/auto_trade/infra/effect_store.py`
- `00_auto_trade/src/auto_trade/app/entry_service.py`
- `00_auto_trade/src/auto_trade/app/entry_execution.py`

## Impact Scope

- Scopes: `runtime`, `unknown`
- Backtest required: `false`
- Safety review required: `true`
- Prompt audit required: `false`

## Required Roles

- Researcher
- Coder
- QA
- Execution/Safety Auditor

## Safety Boundaries

- V3 permits only internal paper-shadow effects over public market data.
- Do not add account/order/signing or testnet/demo execution adapters or fallbacks.
- Do not bypass risk gate, kill switch, duplicate guard, or deterministic clamps.
- Do not edit `.env` values, API keys, credentials, or private tokens.
- Keep stock-side files out of scope unless 대표님 explicitly names them.
- Keep one idea in one final disposition section only.

## Required Checks

- `python3 -m py_compile 00_auto_trade/src/auto_trade/infra/scenario_store.py 00_auto_trade/src/auto_trade/infra/effect_store.py 00_auto_trade/src/auto_trade/app/entry_service.py 00_auto_trade/src/auto_trade/app/entry_execution.py`
- `python3 scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade/infra/scenario_store.py 00_auto_trade/src/auto_trade/infra/effect_store.py 00_auto_trade/src/auto_trade/app/entry_service.py 00_auto_trade/src/auto_trade/app/entry_execution.py`

## Output Contract

- Save a session result under `pipeline/results/session_YYYYMMDD_HHMM_<topic>.md` for meaningful work.
- Include files inspected, changed files, exact tests, safety checks, Phase impact, applied items, and deferred items.
- Do not mark Phase complete without implementation evidence and passing relevant tests.
