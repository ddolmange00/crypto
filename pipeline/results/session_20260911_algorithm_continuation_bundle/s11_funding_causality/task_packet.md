# CRYPTO_PROJECT Task Packet

## Goal

- S11 funding: preserve capture skew admission while enforcing strict source-time causality before grouped factor statistics

## Phase Context

- Active Phase: **V2 rebuild — 실행 중.** S01~S05·S07~S09 및 S16 주요 구현, S12 공통 MODEL 측정 배선 반영. 09-10 진입 원본 보존·거래별 근거·Desk5화면 개편과 비용 R 단위 교정 배포 완료. 엔진7298passed/1skipped, Desk/일일복기287passed(서로 다른 두 실행), 후속 UI127passed·실제 화면 검증. 잔여 계약은 중앙 PLAN이 소유한다.
- Immediate next task: **S12 고정7일 historical A/B 실행 중, S11 자료 계약 보완**. 청산 대표 snapshot 원문·중복·비례 cap 보완은 **엔진7991 passed/1 skipped·소비자347 passed, 663파일 각 실행 전후·실행 간 동일**로 검증했다. 다음 펀딩 판단에서 source 시각 +0.5초 표본이 통계·혼잡 판정에 들어가는 S0를 TEMP 저장소로 재현해 교정 중이다. A/B 입력의 해당 경로 도달성도 조사 중이며 경제 효과·S11 패밀리·FVG 및 S06/S10·S13~S18은 열린 상태다. [최신 증거](pipeline/results/session_20260911_algorithm_continuation_bundle/s11_snapshot_semantics/results.md)
- Runtime baseline: `paper-shadow @ mainnet public data` (주문·서명 코드 0)`
- Mainnet/live trading: 영구 차단 — 공개 시장데이터 읽기만 허용

## Target Files

- `00_auto_trade/src/auto_trade/infra/flow_observations.py`
- `00_auto_trade/src/auto_trade/app/flow_reader.py`
- `tests/auto_trade/infra/test_flow_observations.py`
- `tests/auto_trade/app/test_flow_reader.py`

## Impact Scope

- Scopes: `runtime`, `tests`, `unknown`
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

- `python3 -m py_compile 00_auto_trade/src/auto_trade/infra/flow_observations.py 00_auto_trade/src/auto_trade/app/flow_reader.py tests/auto_trade/infra/test_flow_observations.py tests/auto_trade/app/test_flow_reader.py`
- `python3 scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade/infra/flow_observations.py 00_auto_trade/src/auto_trade/app/flow_reader.py tests/auto_trade/infra/test_flow_observations.py tests/auto_trade/app/test_flow_reader.py`
- Run targeted pytest for touched script/test behavior

## Notes

Actual TEMP store/default min-n20/reader/factor counterexample preserved in s11_funding_causality/initial_probe.json. No runtime restart, collector, live DB, env or frozen S12 arm edits.

## Output Contract

- Save a session result under `pipeline/results/session_YYYYMMDD_HHMM_<topic>.md` for meaningful work.
- Include files inspected, changed files, exact tests, safety checks, Phase impact, applied items, and deferred items.
- Do not mark Phase complete without implementation evidence and passing relevant tests.
