# L4 native 3m mean-reversion QA and fix verification

- Initial QA task: `task_04495a247793` / `ctx_ae0c5f2b182c`
- Fix verification task: `task_fa5c94754b16` / `ctx_6e8c9d984d96`
- Roles: independent QA/backtester lens, then Grok read-only re-verification

## Accepted initial findings

1. S1: L4 Blueprint trigger and invalidation strings had no 05 evaluator registration, so both legs deferred.
2. S1: `Timeframe.M3` did not prove 180-second native candle cadence.
3. S2: a persistent directional band walk could still pass the single-candle rejection predicate.
4. S2: threshold-only configuration revisions could retain equal detection/opinion identity.
5. S3: `rsi_high=100` was accepted although its strict short predicate was impossible.
6. Conditional S1: leg2 could not express a source-bar-exclusive fresh reclaim boundary.

## Root fixes

- Added exact default trigger evaluators for L4 leg1 and leg2 and registered the L4 invalidation rule.
- Extended typed `TriggerSpec` with aware `not_before`; leg2 only uses closed M3 bars after the source trigger.
- Added timeframe duration and intraday bucket-alignment validation to strategy candle requirements.
- Added a bounded consecutive directional-run veto for local band walks.
- Added a canonical full-configuration fingerprint and trigger/timeframe identity to facts and anchor identity.
- Enforced strict `0 < rsi_low < rsi_high < 100`.
- Added end-to-end watcher, same-source rejection, future reclaim, wrong-duration, misalignment, band-walk,
  configuration-revision, and impossible-boundary tests.

## Re-verification

The Grok follow-up reproduced every prior probe. Both legs no longer return unavailable DEFER, the source M3
cannot arm leg2, a subsequent native closed M3 reclaim can arm it, relabeled/misaligned candles fail, persistent
walk abstains, configuration revision changes opinion identity, and RSI 100 raises a typed configuration error.

Unresolved S0-S3 from the initial findings: none.

