# Flow V3 L2 naked POC migration result

- Date: 2026-07-16
- Slice: `L2_naked_poc_magnet_scalp`
- Legacy input: `NakedPOCRevisit`
- Result: atomic strategy, detector, level fact, Blueprint, registry, manifest, and replay-test migration complete

## Research disposition

- Rejected the legacy rolling 36-hour prior / 12-hour recent surrogate as a stable-session naked POC.
- Adopted completed UTC-daily H1 session identity, exact POC bin bands, explicit touch lifecycle, gap-unknown
  behavior, and censored age semantics.
- External market-profile sources supported session identity and survival/censoring methodology, but did not
  establish crypto net profitability. The legacy "80% within 10 sessions" claim was not verified and was not
  encoded as an edge claim.
- Fixed initial distance, wick, reliability, and ten-session expiry values remain Stage 1 theoretical defaults;
  they require the final locked, cost-aware acceptance process before any profitability statement.

## Implemented contracts

- `02`: `NakedPocFact` with `UNTOUCHED|TOUCHED|UNKNOWN|EXPIRED`, canonical UTC identity, config fingerprint,
  exact POC band, first-touch timestamp, source frame, and watermark.
- `03`: pure range/transition detector selecting the nearest eligible untouched POC and requiring a newly
  closed M15 directional reversal. No env, broker, order, SL, or TP ownership.
- `04`: exact one-to-one Blueprint using reversal body entry, reversal extreme invalidation, and exact POC
  target. Long/short geometry and overlap fail-close are symmetric.
- Lifecycle: the NPOC fact can remain active for days, but each reversal setup expires in 15 minutes and cannot
  be rearmed; a later attempt requires a fresh closed reversal and a new Scenario revision.
- Semantics: target role is neutral `NODE`; entry-band midpoint is explicitly the confirmation close.

## Independent review

- Lifecycle Grok audit: `session_20260716_1209_grok_audit_l2_naked_poc.md`.
- End-to-end Grok audit: `session_20260716_1218_grok_audit_l2_naked_poc_e2e.md`.
- No S0/S1 finding remained. Accepted fixes added UNKNOWN/EXPIRED detector coverage, explicit setup TTL,
  neutral target role, and confirmation-close provenance. Fake evidence-group inflation was rejected.

## Verification evidence

```text
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade
367 tests passed

python3 -m compileall -q 00_auto_trade/src tests/auto_trade
PASS

python3 scripts/diagnostics/safety_invariant_check.py
safety invariant check: PASS

agent-reach check-update
v1.5.0, current
```

Focused modified-scope trailing-whitespace scan passed after cleanup. Repository-wide `git diff --check` is
not clean because pre-existing unrelated edits in `flow_V2/ENGINE_DESIGN_INDEX.md` and `whitepaper/README.md`
contain trailing whitespace; those user/other-agent changes were not modified.

## Status

- L2 strategy: `MIGRATED`.
- `NakedPOCRevisit`: `REWRITTEN`.
- Remaining roster dispositions: 27.
- No runtime bot, collector, mainnet order, `.env`, credential, or dependency operation was performed.
