# Flow V3 BM1 momentum burst completion evidence

Date: 2026-07-16

## Scope

- Strategy: `BM1_momentum_burst_scalp`
- Exact Blueprint: `BM1_MOMENTUM_BURST_SCALP_V1`
- Stage: static contract implementation and test wiring only
- Excluded: production scan composition, live/mainnet execution, profitability or cost-edge confirmation

## Implemented contract

- Closed H1 EMA direction plus closed M15 MACD zero-cross, true slow stochastic K/D cross and ADX/DMI.
- Trigger-excluded prior-20 median volume with bounded RVOL `[2,5]`.
- Controlled impulse shape and causal origin, impulse, prior-stop and measured-move anchors.
- TREND-only and every overlay abstains.
- One 25-40% retrace leg, no close chase or averaging, fresh closed M15 reclaim required.
- Origin stop with prior ATR 0.25 buffer, gross 1R floor, TP1 70% and structural runner 30%.
- Strategy inclusion remains roster state; no architecture/env execution toggle and no strategy order path.

## Independent review disposition

- Grok accepted S1: stochastic `smooth_d` was inert. Fixed true slow K and slow D; added independent-D test.
- Terra accepted S1: H1 history could be shorter than the slow EMA. Added fail-closed configuration validation.
- Terra accepted S1: malformed post-source M15 bars could arm. Added shared duration/alignment/gap validation.
- Terra accepted S2: `max_wait_seconds` was not enforced. Added a watcher leg deadline independent of scenario TTL.
- Terra accepted S2: stop buffer differed from the Goal. Unified BM1 default and documentation at 0.25 prior ATR.
- Terra test gaps accepted: added ADX golden vector and default `StrategyEvaluator` exact-detector coverage.

## Verification

- Focused BM1/requirements/watcher: 31 passed.
- Full `tests/auto_trade`: 397 passed.
- `python3 -m compileall -q 00_auto_trade/src/auto_trade`: passed.
- `python3 scripts/diagnostics/safety_invariant_check.py`: `PASS`.
- BM1 strategy/Blueprint scan for env, broker, executor, submit and order-coordinate ownership: no matches.

## Honest status

BM1 is complete at the Flow V3 static contract/test-wired slice. It is not yet wired into production scan
composition and has no verified net-cost edge. Those remain cross-slice Phase 3 and final validation work.
