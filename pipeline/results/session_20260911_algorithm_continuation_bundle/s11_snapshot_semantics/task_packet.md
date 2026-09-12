# CRYPTO_PROJECT Task Packet

## Goal

- S11 forceOrder representative snapshot raw evidence, duplicate and aggregation semantics

## Phase Context

- Active Phase: **V2 rebuild — 실행 중.** S01~S05·S07~S09 및 S16 주요 구현, S12 공통 MODEL 측정 배선 반영. 09-10 진입 원본 보존·거래별 근거·Desk5화면 개편과 비용 R 단위 교정 배포 완료. 엔진7298passed/1skipped, Desk/일일복기287passed(서로 다른 두 실행), 후속 UI127passed·실제 화면 검증. 잔여 계약은 중앙 PLAN이 소유한다.
- Immediate next task: **S12 historical maker 노출·경제 비교 실행 중** → 의존성에 따라 S11·S13~S18 및 S06·S10 잔여. 09-11 자정 시작의 첫날 손익 소실·종료 밖 자정 포함을 교정했다. **엔진7926 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**. core5 고정 7개 KST일 입력을 검증하고 전체 A/B를 시작했다. 경제 효과는 아직 미측정이며 S11 패밀리·지속 FVG도 열린 상태다. [최신 검증](pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/historical_results.md)
- Runtime baseline: `paper-shadow @ mainnet public data` (주문·서명 코드 0)`
- Mainnet/live trading: 영구 차단 — 공개 시장데이터 읽기만 허용

## Target Files

- `00_auto_trade/src/auto_trade/observe/sources/binance_ws.py`
- `00_auto_trade/src/auto_trade/observe/models.py`
- `tests/auto_trade/observe/test_cascade.py`
- `tests/auto_trade/observe/test_capture.py`
- `tests/auto_trade/infra/test_observation_snapshots.py`

## Impact Scope

- Scopes: `analysis`, `tests`
- Backtest required: `true`
- Safety review required: `false`
- Prompt audit required: `false`

## Required Roles

- Researcher
- Coder
- QA
- Backtester

## Safety Boundaries

- V3 permits only internal paper-shadow effects over public market data.
- Do not add account/order/signing or testnet/demo execution adapters or fallbacks.
- Do not bypass risk gate, kill switch, duplicate guard, or deterministic clamps.
- Do not edit `.env` values, API keys, credentials, or private tokens.
- Keep stock-side files out of scope unless 대표님 explicitly names them.
- Keep one idea in one final disposition section only.

## Required Checks

- `python3 -m py_compile 00_auto_trade/src/auto_trade/observe/sources/binance_ws.py 00_auto_trade/src/auto_trade/observe/models.py tests/auto_trade/observe/test_cascade.py tests/auto_trade/observe/test_capture.py tests/auto_trade/infra/test_observation_snapshots.py`
- Run relevant pytest plus backtest/shadow checks for changed signal/risk/execution behavior

## Output Contract

- Save a session result under `pipeline/results/session_YYYYMMDD_HHMM_<topic>.md` for meaningful work.
- Include files inspected, changed files, exact tests, safety checks, Phase impact, applied items, and deferred items.
- Do not mark Phase complete without implementation evidence and passing relevant tests.
