# Flow V3 L3 trendline bounce atomic migration

## Scope

- Migrate `L3_trendline_bounce_day` as one detector + one exact Blueprint unit.
- Replace legacy coordinate-coupled trendline signal behavior with causal evidence and replayable dynamic geometry.
- Keep entry, SL/TP finalization, sizing, risk and order effects outside strategy.
- No `.env`, credential, dependency, collector, bot, broker or runtime change.

## Research disposition

- Adopted: closed-bar right-confirmed pivots, trigger-excluded log-price fit, constrained extreme envelope,
  independent proximity clusters, bounded trigger contact, next-index retest and strict target separation.
- Initial values (`width=3`, `touches=3`, fit `0.5 ATR`, touch `0.1 ATR`, reclaim `0.25 ATR`, volume `1.2x`)
  are theoretical priors only. No profitability claim is made before cost/capacity stress and locked OOS validation.
- Rejected: importing the legacy runtime as V3 authority, current-bar self-fit, deep penetration counted as bounce,
  horizontal LevelBook storage for a moving line, detector-owned entry/SL/TP, and a strategy mode env toggle.

## Implemented

- `TrendlineGeometry` stores slope/intercept, fit and projection indexes, ATR/tolerance, touch count and every fit
  setting needed to replay the line. `MicroAnchor(TRENDLINE)` requires that typed geometry and aligned band midpoint.
- `TrendlineBounceDetector` uses only closed M15 bars, excludes the trigger from fit/ATR/volume, constrains support
  below all lows and resistance above all highs, rejects unconfirmed pivots and invalid dependent windows.
- Trigger contact is `abs(extreme-line) <= tolerance`; a deep break followed by close recovery does not qualify.
- Detection facts separate fit-horizon close from bounce-bar close. Full geometry and fit configuration bind both
  anchor fingerprint and opinion identity.
- `L3_TRENDLINE_BOUNCE_DAY_V1` projects only the next M15 index, waits for a retest instead of chasing the bounce,
  uses side-specific buffered invalidation and requires a completely nonoverlapping structural target.
- Default strategy, detector and Blueprint registries plus the 33/57 migration manifest now mark only L1 and L3
  as `MIGRATED`; `TrendlineBounce` is `REWRITTEN`. The remaining 28 strategies stay unresolved.

## Adversarial verification

- Trigger OHLC mutation cannot move fitted geometry.
- Pivot indexes cannot enter the unconfirmed right edge.
- Support/resistance lines do not penetrate fitted extreme series beyond machine precision.
- No-touch, wrong-direction and deep-penetration triggers abstain.
- Long/short fit, invalidation and target geometry are mirrored.
- Same line under different fit configuration produces a different anchor ID.
- Next-index entry stays below the long bounce close and expires after one 15-minute projection window.

## Independent review disposition

- Report: `pipeline/results/session_20260716_1141_grok_audit_l3_trendline.md`; focused audit reported 21 passed.
- Accepted/fixed: full-config anchor fingerprint, explicit fit-horizon/bounce timestamps, direct envelope/pivot tests.
- Accepted/documented: touch count means independent tolerance clusters, not pivot count.
- Rejected as implementation direction: sharing/importing legacy `trade` trendline code. V3 is an intentional causal
  rewrite and legacy producer is deleted at cutover; long-lived dual runtime is not allowed.
- Rejected: equal-quality side tie defect. Long requires bullish close and short bearish close, so one valid trigger
  cannot satisfy both branches.
- Self-audit additionally found and fixed the unbounded one-sided touch condition before final verification.

## Verification

- `python3 -m pytest -q tests/auto_trade` -> 357 passed.
- `python3 -m compileall -q 00_auto_trade/src/auto_trade tests/auto_trade` -> pass.
- `python3 scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade --strict-warnings --skip-env-keys` -> pass.
- `git diff --check -- 00_auto_trade 01_flow_V3 tests/auto_trade` -> pass.

## Remaining

- Migrate or retire the remaining 28 strategies and their exact Blueprints.
- Wire production 01 -> 03 -> 04 composition and later 05/06/07 lifecycle without a legacy fallback path.
- Prove costs, capacity and economic edge only through the final AcceptanceSpec; this slice establishes contracts,
  causality and geometry, not guaranteed return.
