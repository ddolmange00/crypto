# Flow V3 03 Strategy Pilot Result

Date: 2026-07-16 KST

## Scope

- Implemented the first six closed-candle detectors owned by three pilot strategies.
- Bound each pilot `StrategyOpinion` to one unique scenario Blueprint.
- Made all three Blueprints consume the opinion's exact `Level.id`; no nearest-level fallback.
- Kept order, quantity, leverage, broker, risk, manage, environment, and network access out of strategy code.

## Implemented

- `A_pullback_swing`: pullback structure plus H1 trend-continuation quality.
- `B_breakout_day`: closed breakout/retest acceptance plus event-volume quality.
- `S_sweep_reversal_swing`: range-edge sweep plus reclaim/rejection quality.
- Long/short mirrored event definitions, stale/regime/data-health fail-close, typed parameter errors.
- Breakout Blueprint rejects an exact but directionally unbroken anchor with
  `opinion_anchor_not_broken` for both long and short.

## Research

- Moskowitz, Ooi, Pedersen, *Time Series Momentum*, JFE 2012.
- Marshall, Nguyen, Visaltanachoti, *Time-Series Momentum versus Moving Average Trading Rules*.
- Blume, Easley, O'Hara, *Market Statistics and Technical Analysis: The Role of Volume*.
- Cont, Kukanov, Stoikov, *The Price Impact of Order Book Events*.
- Ponzi, Lillo, Mantegna, *Market reaction to temporary liquidity crises and the permanent market impact*.

The papers support event/evidence structure, not guaranteed profitability or universal crypto thresholds.
Initial numbers remain Stage 1 priors for later point-in-time validation.

## Independent Review

- Grok first pass found six issues: distant-wick pullback anchor, breakout chase reward, ignored opinion
  anchor, deepest-sweep preference, configuration exception leakage, and a dead condition.
- All six were accepted after local code confirmation and fixed with counterexample tests.
- Grok second pass confirmed those six closed and found one residual S2: unbroken breakout anchor escaped
  into generic geometry validation. It was accepted and fixed with typed long/short rejection tests.
- Review scope was the three pilot strategies only; it is not evidence that the remaining roster is complete.

## Verification

- `python3 -m pytest -q tests/auto_trade/strategy tests/auto_trade/scenario` -> 69 passed.
- `python3 -m pytest -q tests/auto_trade` -> 321 passed.
- `python3 -m compileall -q 00_auto_trade/src` -> pass.
- `python3 scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade --strict-warnings --skip-env-keys` -> pass.
- Strategy forbidden dependency scan for risk/execute/manage/broker/executor/submit/env access -> no matches.
- Scoped trailing-whitespace scan was cleaned; repository-wide `git diff --check` still reports pre-existing
  whitespace in unrelated dirty files and was not treated as this slice's result.

## Files

- Added `00_auto_trade/src/auto_trade/strategy/families/common.py`.
- Added `trend_pullback.py`, `breakout_retest.py`, `sweep_reversal.py`, and family exports.
- Updated strategy defaults, evaluator/confluence identity behavior, and scenario pilot Blueprints.
- Added/updated pilot detector, confluence, and scenario materializer tests.
- Updated `01_flow_V3/03_strategy/research.md`, `plan.md`, and root `PLAN.md`.

## Remaining

- Harvest and classify the remaining legacy strategy/engine roster.
- Implement each remaining strategy's pure detectors and unique Blueprint; do not activate placeholder specs.
- Compose the production Observe -> Strategy -> Scenario path and prove legacy references are zero before deletion.

## Tools And Roles

- Skills: `agent-reach`, `orchestration`, TDD workflow, verification-before-completion discipline.
- Roles: lead implementation/review; Grok model-independent adversarial reviewer.
- No `.env`, credentials, dependencies, runtime collector, bot process, or order endpoint was changed or started.
