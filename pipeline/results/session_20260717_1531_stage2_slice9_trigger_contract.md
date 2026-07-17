# Stage 2 slice 9 — E-TC trigger contract implementation

- Date: 2026-07-17 KST
- Scope: `00_auto_trade/src/auto_trade/{entry,scenario,weapons}` and matching `tests/auto_trade`
- Constraint: no bot/runtime start, no mainnet, no git commit

## Adjudication implemented

- B/S: M15 trigger, 4500s patience, 4500s detection TTL, source evidence watermark as `not_before`.
- L3: M15 trigger, 900s patience, 1800s detection TTL, next M15 close as `not_before`; only L3 uses inclusive `close_time >= not_before`.
- Watcher: `captured_at < not_before` defers; equality evaluates. Existing inclusive expiry and its precedence remain unchanged.
- L1: current-mark FVG window evaluator.
- Roster: B/S/L3/L1 promoted to ACTIVE; L2 remains DISABLED pending canonical NakedPocFact watcher input.

## TDD evidence

1. Initial RED: focused 58-test selection produced 8 expected assertion failures covering activation, watcher pre-boundary skip, B/S M15/4500 timing, L3 inclusive boundary/TTL, and L1 evaluator maps; collection succeeded.
2. Initial GREEN: the focused selection passed 59/59 after implementation.
3. Adversarial review RED: unsafe detector parameter overrides (B/S=3600s, L3=900s) produced 3 expected failures and proved split timing authority.
4. Root fix: detector parameter schemas now fail closed below B/S 4500s and L3 1800s; focused lower-bound tests passed 18/18.
5. Boundary/integration suite: B/S long+short source-bar exclusion, all four subsequent M15 closes, exact +4500 expiry; L3 long+short pre-boundary skip, exact-not_before inclusion, exact +1800 expiry; L1 long+short mark-window through production WeaponAssembly to EntryIntent. `test_stage2_slice9_contracts.py` passed 11/11.

## Independent review disposition

- Contract mapper (read-only): PROCEED; preserve strict `>` for B/S/BM1/L4 and scope inclusive `>=` to L3. Accepted and implemented.
- Temporal reviewer (REFUTE, read-only): S1 split authority between manifest TTL and detector TTL override. Accepted; root-fixed with parameter lower bounds and regression tests. S0=0 after remediation.
- QA reviewer (read-only): S0=0, S1=0 after remediation. Static production registry/WeaponAssembly is ready for this slice. Actual detector→materializer→watcher ScanPipeline composition is not yet runtime-wired and remains the explicit Phase 3 item; no operational claim is made.
- Remaining L2 fact lifecycle is intentionally not bypassed.

## Skills and checks

- Used: `executing-plans`, `test-driven-development`, `systematic-debugging`, `requesting-code-review`, `verification-before-completion`.
- `git diff --check` on scoped code/tests/docs: exit 0, no output.
- Final acceptance commands are executed after this record is written; exact terminal output is reported in the session closeout.

## Files and ownership boundary

- Shared trigger/watcher behavior: `entry/trigger.py`, `entry/watcher.py`.
- Strategy-owned timing/evaluator contracts: B/S/L3/L1 weapon blueprints, detectors, evaluators, manifests.
- Contract tests: watcher, composition, manifests, strategy-specific tests, and `weapons/test_stage2_slice9_contracts.py`.
- Documentation: `01_flow_V3/05_entry/plan.md` item 10 and `01_flow_V3/PLAN.md` R1.
- No files under risk/execute/infra were changed by this slice.
