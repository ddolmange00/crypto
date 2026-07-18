# Grok independent audit - L4 native 3m mean reversion

- Date: 2026-07-16
- Task: `task_b479854406a0`
- Dispatch: `ctx_59baaeec69a2`
- Scope: L4 detector, Blueprint, shared explicit-expiry change, defaults, registries, manifest, focused tests

## Verification

The read-only auditor ran the nine focused L4 tests and adversarial probes. It tried to refute native M3-only
input, closed-bar causality, trigger-excluded population BB and prior ATR, current-trigger RSI semantics,
configuration bounds, full overlay/range fail-close, long/short geometry, anchor identity/provenance,
conditional two-leg construction, structural stop, exact frozen-mean target, absolute setup TTL, idempotency,
one-to-one registry ownership, migration labels, and prohibited imports.

## Disposition

- S0: none.
- S1: none.
- Accepted S3: RSI intentionally includes the closed trigger as confirmation; L4 currently has one honest
  STRUCTURE evidence group; rejection-body anchor midpoint is the documented confirmation close.
- Uncertain S2: economic edge remains unverified and is intentionally outside the formula audit.

No S3 item required a behavior change. Freezing RSI would change the declared confirmation meaning, inventing a
second evidence group would inflate confluence, and replacing confirmation close with geometric body midpoint
would remove the intended reference price. All three semantics remain explicit in code/source/docs.

Result: the requested L4 formula, causality, handoff, geometry, and import claims were not refuted.
