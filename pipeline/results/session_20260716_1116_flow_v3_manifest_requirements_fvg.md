# Flow V3 manifest, requirements, micro-anchor, and L1 FVG slice

## Scope

- Implement explicit legacy 33 strategy / 57 engine migration accounting.
- Add fail-closed typed observation requirements and parameter-bound candle lookback.
- Add causal strategy-owned micro-anchor and mandatory/alternative anchor contracts.
- Migrate `L1_fvg_reclaim_day` as the first complete nonpilot detector + Blueprint unit.
- No `.env`, credentials, dependency, collector, bot, broker, or order runtime change.

## Implemented

- `migration_manifest.py` records exact strategy/engine ownership, coupling and disposition. Only
  `TrendInitiation` remains owner-required; `R_research` is rejected as a catchall.
- `StrategySpec` declares supported sides/regimes, field source/type/freshness, candle continuity/freshness and
  numeric-lookback-bound minimum bars. Failed preflight prevents detector execution and returns ABSTAIN.
- `MicroAnchor` carries causal ID/kind/band/role/owner/frame/source/times. Confluence binds anchor payload to opinion
  identity, deduplicates identical evidence and rejects conflicts/staleness.
- `AnchorContract(all_of, one_of)` is checked against LevelBook and micro-anchor kinds before Blueprint execution.
- L1 detects only a previously confirmed closed three-bar FVG, rejects a pre-trigger far-edge close-through, requires
  a closed midpoint reclaim, and emits no entry/SL/TP/qty/order object.
- `L1_FVG_RECLAIM_DAY_V1` consumes the exact micro-anchor band, uses side-specific buffered far-edge invalidation,
  and selects only a nonoverlapping structural target. `FVGSignal` is the sole engine marked `REWRITTEN`.

## Adversarial cases

- Trigger bar cannot also confirm the FVG.
- Already traversed gaps abstain.
- Anchor payload changes alter opinion identity; stale/conflicting anchors fail closed.
- Dynamic lookback increases the preflight minimum candle count.
- Bearish target bands overlapping the FVG entry were reproduced and fixed with strict band separation.
- Migration cutover still fails because all remaining dispositions are unresolved.

## Verification

- `python3 -m pytest -q tests/auto_trade/strategy tests/auto_trade/scenario` -> 93 passed before the final bearish regression.
- `python3 -m pytest -q tests/auto_trade` -> 346 passed after the final bearish regression.
- `python3 -m compileall -q 00_auto_trade/src` -> pass.
- `python3 scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade --strict-warnings --skip-env-keys` -> pass.
- Forbidden legacy/order/mainnet dependency scan in V3 strategy/scenario -> no matches.

## Remaining

- Resolve and migrate or retire the remaining 29 legacy strategy dispositions; 28 require real detector/Blueprint
  work and `R_research` requires deletion/cutover treatment.
- Add actual producer facts for data-missing strategies before activating placeholders.
- Compose production 01 -> 03 -> 04 and prove legacy caller/state migration before deletion.
- Profitability is not established by this slice; cost/capacity and locked holdout validation remain mandatory.

## Research disposition

- Adopted: causal closed-bar pattern definition, strict no-overlap, freshness, exact provenance and cost-aware later gate.
- Rejected: ICT/FVG label as evidence of profitability, current-bar confirmation, env inclusion switch, detector-owned
  SL/TP, generic scenario fallback and nearest target with overlapping bands.
- Independent review: Grok adversarial audit dispatched read-only; accepted findings will be appended after code-level verification.

## Independent review disposition

- Report: `pipeline/results/session_20260716_1117_grok_audit_l1_fvg.md`; focused 24 passed.
- Accepted/fixed: short causal anchor assertions, detector default 8 alignment, explicit legacy 50 non-parity,
  close-only freshness documentation, and parameterized reliability/anchor expiry.
- Accepted/design-fixed: repeated future `fvg_mid_reclaim` trigger was replaced by an explicit
  `fvg_reclaim_entry_window` requiring fresh anchor + current mark inside band.
- Deferred to 05 contract: watcher must emit one idempotent intent and refuse stale/out-of-band entry windows.
- Rejected: forming-bar lookahead, unowned micro-anchor, overlapping target, and global cutover claims; code/tests
  demonstrate the opposite in the inspected scope.
