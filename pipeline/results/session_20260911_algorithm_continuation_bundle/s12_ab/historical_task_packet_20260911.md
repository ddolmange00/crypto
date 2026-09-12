# CRYPTO_PROJECT Task Packet

## Goal

- S12 historical maker exposure and economic comparison on preserved inputs with current frozen source, common capital and chronological measurement

## Phase Context

- Active Phase: **V2 rebuild — 실행 중.** S01~S05·S07~S09 및 S16 주요 구현, S12 공통 MODEL 측정 배선 반영. 09-10 진입 원본 보존·거래별 근거·Desk5화면 개편과 비용 R 단위 교정 배포 완료. 엔진7298passed/1skipped, Desk/일일복기287passed(서로 다른 두 실행), 후속 UI127passed·실제 화면 검증. 잔여 계약은 중앙 PLAN이 소유한다.
- Immediate next task: **S12 historical maker 노출·경제 비교** → 의존성에 따라 S11·S13~S18 및 S06·S10 잔여. 실행 선언 최초 철회→CAS/prepare/claim/accept/taker-fill, accepted maker 복구·부분대사·보호·cutoff 잔여 처리를 구현·검증했고 R2 두 S1을 종결했다. **최신 엔진7830 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**. S11 패밀리·지속 FVG와 과거 MODEL tail의 maker0·경제 효과 미측정은 유지한다. [후속 증거](pipeline/results/session_20260911_algorithm_continuation.md)
- Runtime baseline: `paper-shadow @ mainnet public data` (주문·서명 코드 0)`
- Mainnet/live trading: 영구 차단 — 공개 시장데이터 읽기만 허용

## Target Files

- `00_auto_trade/src/auto_trade/replay/experiment.py`
- `00_auto_trade/src/auto_trade/replay/driver.py`
- `00_auto_trade/src/auto_trade/replay/dataset.py`
- `pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/run_captured_pair.py`

## Impact Scope

- Scopes: `unknown`
- Backtest required: `false`
- Safety review required: `false`
- Prompt audit required: `false`

## Required Roles

- Researcher

## Safety Boundaries

- V3 permits only internal paper-shadow effects over public market data.
- Do not add account/order/signing or testnet/demo execution adapters or fallbacks.
- Do not bypass risk gate, kill switch, duplicate guard, or deterministic clamps.
- Do not edit `.env` values, API keys, credentials, or private tokens.
- Keep stock-side files out of scope unless 대표님 explicitly names them.
- Keep one idea in one final disposition section only.

## Required Checks

- `python3 -m py_compile 00_auto_trade/src/auto_trade/replay/experiment.py 00_auto_trade/src/auto_trade/replay/driver.py 00_auto_trade/src/auto_trade/replay/dataset.py pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/run_captured_pair.py`

## Output Contract

- Save a session result under `pipeline/results/session_YYYYMMDD_HHMM_<topic>.md` for meaningful work.
- Include files inspected, changed files, exact tests, safety checks, Phase impact, applied items, and deferred items.
- Do not mark Phase complete without implementation evidence and passing relevant tests.
