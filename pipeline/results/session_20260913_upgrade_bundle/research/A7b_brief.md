# Adversarial re-review (REFUTE) — U3b: the U3 slice after your A7 findings, 2026-09-13

You are gpt-6-astra acting as an independent reviewer. The working directory is a git worktree at `0bea3831` with the UNCOMMITTED reworked slice U3b applied (`git diff` is the slice; new files under `entry/premise.py` and tests). Read-only: never start the bot, never touch `data/**`, `.env`, or any process. Pure-function probes with `python -B` and `:memory:` sqlite are welcome (`PYTHONPATH=00_auto_trade/src`).

Your previous review of the same slice (`A7`, findings 1–5 + `validated_through` + `except sqlite3.Error: pass`) is what the worker was asked to fix. Verify each fix WITH YOUR OWN COUNTEREXAMPLE FROM A7, and hunt for regressions the fixes introduced:

1. A7 S0 — premise cancel on a snapshot captured AFTER the decision time (`coherent_watermark=t, captured_at=t+10s, RANGE.entered_at=t+10s`): must NOT cancel at `t`; a snapshot captured `<= t` with the regime flip MUST cancel; the cancel receipt must be stamped at the knowledge time it was decided on (not `t`). Check every consumer of `CoherentSnapshotRegistry.current(...)` on the premise path (intent / reservation / submit / pending), and recovery after crash.
2. A7 S1 — pending premise cancel classification: `_abandon_zero_fill_passive` with the in-memory `SqliteScenarioStore` must end in the premise disposition (not structural INVALIDATED) and `read_leg_disposition_reasons()` must return `premise_invalidated:<axis>:...` for pending, taker-fallback and recovery paths. Confirm the classification is a typed/explicit mapping, not a substring test, and that no OTHER reason string that legitimately contains "invalidat" changed class.
3. A7 S1 — READY double claim: repro (equity 10,000; BTC open risk 100; the same READY's PARTIALLY_CONSUMED reservation risk 100; READY claim 200; cluster cap 400; ADD claim 50) must give portfolio remaining 400 / cluster 200 → `select_one` in BOTH lanes (entry and management). Then break it: two READY intents on one symbol, one fully reserved and one not; a reservation in a non-active state; a READY intent whose reservation row is missing.
4. A7 S2 — unobservable validation JSON (malformed) → "unobserved", no cancel, reason logged.
5. A7 S2 — `disposition_reason` immutable through the first seal on BOTH fresh and migrated DBs (your 3-row table).
6. `validated_through`: a future value must be refused; it must refresh on every successful re-validation; staleness explicitly not gated (documented).
7. The dashboard `except sqlite3.Error: pass` is gone (reason string surfaced); the premise read has no debug-only fallback.
Cross-cutting: byte-compat of pre-U3b intents (`intent_json` round-trip, `payload_digest`, idempotency keys) still holds; no new `except: pass`; no order/account/signing path; tests assert behaviour not mocks; each fix has a regression test that fails when the fix is reverted (spot-check two by reading).

## Output
Findings list (S0 first; file:line in this worktree; concrete repro; accepted/rejected/uncertain from YOUR reading), then a one-paragraph landing verdict for `feature/v2-rebuild` HEAD (which carries U9-c, hot-fixes 5/6 and Desk changes; no file overlap with this slice). Write the whole review to the output path given on the command line. Terse and specific.
