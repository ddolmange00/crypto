# CRYPTO_PROJECT Task Packet

## Goal

- S11 typed observation revisions and restart evidence

## Phase Context

- Active Phase: **V2 rebuild — 실행 중.** S01~S05·S07~S09 및 S16 주요 구현, S12 공통 MODEL 측정 배선 반영. 09-10 진입 원본 보존·거래별 근거·Desk5화면 개편과 비용 R 단위 교정 배포 완료. 엔진7298passed/1skipped, Desk/일일복기287passed(서로 다른 두 실행), 후속 UI127passed·실제 화면 검증. 잔여 계약은 중앙 PLAN이 소유한다.
- Immediate next task: **S12 maker A/B 정책 노출·경제 비교** → 의존성에 따라 S11·S13~S18 및 S06·S10 잔여. 09-11 제한 pair 이후 3,037틱 MODEL tail에서 양쪽 진입·종결 각1건, 비용 표본 각1개를 확인했다. maker 선택0으로 효과 미측정이다. S11 연결 종료1,140검증, S06 Hurst 계산 재사용1,267검증·순수 CPU 비교 완료. [후속 증거](pipeline/results/session_20260911_algorithm_continuation.md)
- Runtime baseline: `paper-shadow @ mainnet public data` (주문·서명 코드 0)`
- Mainnet/live trading: 영구 차단 — 공개 시장데이터 읽기만 허용

## Target Files

- `00_auto_trade/src/auto_trade/observe/models.py`
- `00_auto_trade/src/auto_trade/observe/sources/binance_ws.py`
- `00_auto_trade/src/auto_trade/observe/cascade.py`
- `00_auto_trade/src/auto_trade/observe/conditions.py`
- `00_auto_trade/src/auto_trade/observe/builder.py`
- `00_auto_trade/src/auto_trade/infra/observation_snapshots.py`
- `00_auto_trade/src/auto_trade/app/scan.py`
- `00_auto_trade/src/auto_trade/app/bootstrap.py`

## Impact Scope

- Scopes: `analysis`, `runtime`, `unknown`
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

- `python3 -m py_compile 00_auto_trade/src/auto_trade/observe/models.py 00_auto_trade/src/auto_trade/observe/sources/binance_ws.py 00_auto_trade/src/auto_trade/observe/cascade.py 00_auto_trade/src/auto_trade/observe/conditions.py 00_auto_trade/src/auto_trade/observe/builder.py 00_auto_trade/src/auto_trade/infra/observation_snapshots.py 00_auto_trade/src/auto_trade/app/scan.py 00_auto_trade/src/auto_trade/app/bootstrap.py`
- `python3 scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade/observe/models.py 00_auto_trade/src/auto_trade/observe/sources/binance_ws.py 00_auto_trade/src/auto_trade/observe/cascade.py 00_auto_trade/src/auto_trade/observe/conditions.py 00_auto_trade/src/auto_trade/observe/builder.py 00_auto_trade/src/auto_trade/infra/observation_snapshots.py 00_auto_trade/src/auto_trade/app/scan.py 00_auto_trade/src/auto_trade/app/bootstrap.py`
- Run relevant pytest plus backtest/shadow checks for changed signal/risk/execution behavior

## Output Contract

- Save a session result under `pipeline/results/session_YYYYMMDD_HHMM_<topic>.md` for meaningful work.
- Include files inspected, changed files, exact tests, safety checks, Phase impact, applied items, and deferred items.
- Do not mark Phase complete without implementation evidence and passing relevant tests.
