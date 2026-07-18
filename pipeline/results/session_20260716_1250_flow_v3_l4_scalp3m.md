# Flow V3 L4 native 3m mean-reversion migration result

- Date: 2026-07-16
- Slice: `L4_scalp3m_mr_scalp`
- Legacy input: `Scalp3m`
- Result: code-level StrategySpec, detector, Blueprint, 05 watcher contracts, registries, manifest, and tests complete

## Research disposition

- Rejected legacy native-3m-to-15m fallback, hidden env gates, broad confluence verdict, detector-owned ATR stop,
  fixed 1.5R/2.5R targets, same-bar fill assumptions, automatic averaging/grid, and cost-free edge claims.
- Academic evidence supports state-dependent short-horizon reversal and microstructure effects, not a guaranteed
  causal 3-minute crypto profit. A public 2026 BTC 3m BB/RSI example was negative, so no profit claim was made.
- Adopted native closed M3 only, frozen pre-trigger population BB, current-trigger Wilder RSI confirmation,
  prior Wilder ATR normalization, RANGE-only operation, all risky-overlay abstention, and cost-edge pending.
- Raw volume/OBI was not promoted to independent evidence because the current snapshot lacks a causal
  exhaustion/absorption fact separating reversal from informed continuation.

## Implemented contracts

- `03`: pure detector with full typed lookback/config bounds, trigger-excluded BB, M3 rejection reclaim,
  shock-range cap, directional band-walk veto, long/short mirror, six-minute absolute TTL, and full identity.
- `04`: exact S7 Blueprint with confirmed-body leg1, finite outer-band pocket leg2, prior-ATR-buffered structural
  invalidation, exact frozen mean target, and no fixed-R geometry.
- `05`: exact leg trigger registry and invalidation registry. Leg2 requires a new closed M3 after
  `TriggerSpec.not_before`; the source rejection bar cannot arm it.
- Requirements: candle count, freshness, gaps, exact timeframe duration, and UTC intraday bucket alignment all
  fail closed before detector execution.
- Roster/manifest: L4 `MIGRATED`; legacy `Scalp3m` `REWRITTEN`; 26 strategy dispositions remain.

## Independent review

- Pre-implementation local audit: `l4_scalp3m_mr_scalp_audit_20260716.md`.
- Grok formula/contract audit: `session_20260716_1232_grok_audit_l4_scalp3m.md`.
- QA finding absorption and Grok re-verification: `session_20260716_1248_l4_scalp3m_qa_and_fix.md`.
- Final re-verification left no unresolved S0-S3 from the accepted QA findings.

## Verification evidence

```text
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade
380 tests passed

python3 -m compileall -q 00_auto_trade/src tests/auto_trade
PASS

python3 scripts/diagnostics/safety_invariant_check.py
safety invariant check: PASS

agent-reach check-update
v1.5.0, current
```

Modified-scope whitespace scan passed. Repository-wide `git diff --check` remains nonzero only for pre-existing
unrelated trailing whitespace in `flow_V2/ENGINE_DESIGN_INDEX.md` and `whitepaper/README.md`; those changes were
not modified.

## Boundaries

- This is code-contract migration, not production composition or profitability validation.
- Public M3 collector/parser into normalized `SymbolSnapshot`, 01→03→04→05 runtime composition, 04/07
  spread/depth/impact feasibility, and 09 locked cost-aware acceptance remain explicit later-phase work.
- No bot/collector runtime, mainnet order, `.env`, credential, dependency, or execution scope was started.
