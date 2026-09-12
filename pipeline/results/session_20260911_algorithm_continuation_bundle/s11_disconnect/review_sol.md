# S11 disconnect lifecycle — independent safety/QA REFUTE review

Date: 2026-09-11 KST  
Role: independent safety/QA reviewer; source author inactive; lead owns integration/fixes  
Verdict for the immediate 4-line source change: **PASS — accepted bugs: 0**  
Scope status: **the whole S11 remains incomplete**. Typed coverage witness/revision and persistence/restart-discard work remain outside this review.

## Scope and safety boundary

Inspected the current whole `ForceOrderCollector.__init__`, `_loop`, and `read` implementations, the complete new parametrized test and its nearby coverage/restart tests, the cascade classifier and capture consumer, and every supplied file in this S11 evidence bundle. No application runtime, live collector, real network, thread start, store, or engine/test edit was used.

The independent probes replaced `websockets.connect` before collector construction, prohibited `socket.socket.connect` and `threading.Thread.start`, and invoked `_loop()` directly. Pytest used unique system TEMP base directories. Product source and test hashes were unchanged after all checks.

## Accepted

None.

## Rejected

### R1 — S1: a terminated epoch can still become measured `NO_EVENT` during socket cleanup/backoff

**Rejected.** The inner `finally` begins immediately after `async for` terminates and clears `_covered_since_wall` under the same lock used by `read()` before watcher cancellation or async-context cleanup: `00_auto_trade/src/auto_trade/observe/sources/binance_ws.py:294-304`. The async context exits only after that block, and exception backoff begins later at lines 305-317.

`read()` snapshots `_covered_since_wall` under `_lock` and derives `connected` from it at lines 379-383; a cleared epoch therefore reaches `ReceptionStatus.DISCONNECTED` at lines 409-445. The cascade consumer rejects `not read.connected` before the quiet shortcut at `00_auto_trade/src/auto_trade/observe/cascade.py:135-154`. Capture passes the read into that classifier at `00_auto_trade/src/auto_trade/observe/capture.py:442-475`.

The supplied identical actual-loop probe separates the defect from the fix: pre-change SHA-256 `a47cea177fba798cc8badf07e73d9f39472bbe3d157c03d948399485f36ba90f` produced 7 failed cleanup/backoff assertions; current SHA-256 `41e9f654bb72b799db21cb33bf3ecbebaaf3dee82fcaac1666389bac3a743367` produced 16/16 passing checks. Independent rerun: `sol_probe.json`, failed=0, network connections=0, collector threads started=0.

### R2 — S1: normal end, stream exception, or task cancellation bypasses the early close

**Rejected.** All three exits cross the inner `finally`; `CancelledError` is not swallowed by the outer `except Exception`, while the outer `finally` retains the defensive clear at `binance_ws.py:318-320`. The actual `_loop` test drives all three cases at `tests/auto_trade/observe/test_cascade.py:610-719`, including cleanup before its first await and after suspension. Independent exact rerun: 3 passed, 0 failed/errors/skips (`sol_actual_loop.xml`, `sol_actual_loop.log`).

### R3 — S2: reconnect reuses the old epoch or lets cold-start/partial coverage become measured quiet

**Rejected.** Construction starts disconnected at `binance_ws.py:193-220`. Each successful connection installs a new wall-clock epoch and clears prior in-memory receipt/bucket state at lines 275-283. `read()` requires the current epoch to predate the closed minute start before it can emit fully observed quiet at lines 377-445.

The actual-loop test proves cold-start disconnected, second-epoch partial abstention, and later full-minute recovery at `test_cascade.py:632-717`. Nearby boundary locks cover cold-start and exact partial/full intersections at lines 377-422. Independent cascade/capture/conditions rerun: 122 passed, 0 failed/errors/skips (`sol_targeted.xml`, `sol_targeted.log`).

### R4 — S2: stop-watcher concurrency can reopen coverage, close the wrong epoch, or leave a pending watcher

**Rejected in the inspected scope.** Static order is coverage clear at `binance_ws.py:302-303`, then `watcher.cancel()` at line 304. The independent concurrency probe forced the real watcher task to enter its sleep before stream failure. At `__aexit__` entry, coverage was closed and cancellation was requested; after one event-loop turn the watcher was cancelled and done. Pending tasks=0, fake connection close calls=0, real network connections=0, collector threads started=0 (`sol_watcher_concurrency.py`, `sol_watcher_concurrency.json`).

### R5 — S3: the new test is a hand-built read-only fixture that does not exercise the real loop

**Rejected.** It invokes `collector._loop()` directly at `test_cascade.py:694-701`; only the connection factory, clock, sleeps, socket connect, and thread start are isolated. It observes the real `read()` and cascade consumer at lines 625-630 and asserts every recorded stage at lines 705-717. The supplied before/after probe also holds the harness constant while the source digest changes, and its red result reproduces the original defect.

## Uncertain / limits

No unresolved finding remains inside the requested 4-line lifecycle scope.

The pre-S11 full-suite result `7669 passed, 1 skipped` is baseline only and is **not** post-S11 proof. I did not rerun the full engine suite because this review was explicitly limited to the current disconnect lifecycle and focused offline checks. The supplied post-change 316-test regression is consistent with the patch but was author evidence; my independent evidence is the 3-case exact run, 122-test consumer run, actual-loop probe, and watcher-concurrency probe.

Typed coverage witness, same-watermark revision, persistence, and restart-discard boundaries remain explicitly outstanding in `01_flow_V3/01_observe/plan.md:579-590`; this review does not close them or mark the whole S11 complete.

## Independent verification evidence

- `python -B -m pytest -vv tests/auto_trade/observe/test_cascade.py::test_actual_loop_closes_coverage_before_socket_cleanup_and_backoff ...` → 3 passed; `sol_actual_loop.xml`.
- `python -B -m pytest -q tests/auto_trade/observe/test_cascade.py tests/auto_trade/observe/test_capture.py tests/auto_trade/observe/test_conditions.py ...` → 122 passed; `sol_targeted.xml`.
- `python -B pipeline/results/session_20260911_algorithm_continuation_bundle/s11_disconnect/probe_disconnect.py` → 16 passed checks, 0 failed, network=0, threads=0; `sol_probe.json`.
- `python -B pipeline/results/session_20260911_algorithm_continuation_bundle/s11_disconnect/sol_watcher_concurrency.py` → watcher cancelled/done, pending=0, network=0, threads=0; `sol_watcher_concurrency.json`.
- `git diff --check -- 00_auto_trade/src/auto_trade/observe/sources/binance_ws.py tests/auto_trade/observe/test_cascade.py` → exit 0; only Git's existing LF→CRLF advisory was printed.

Authoritative post-review hashes:

- `00_auto_trade/src/auto_trade/observe/sources/binance_ws.py`: `41E9F654BB72B799DB21CB33BF3ECBEBAAF3DEE82FCAAC1666389BAC3A743367` (matches bundled `.after`).
- `tests/auto_trade/observe/test_cascade.py`: `E49409B72F38A0CC604895F51E828B697C7CEA4F1D23C7DFE16647A375FB4B1B` (matches bundled `.after`).

The `root-cause-trace` flow was used to verify the author’s fix by tracing `_covered_since_wall` producer→`read()`→cascade/capture consumers and reproducing red/green on the actual coroutine. The `safe-probe` boundary kept all execution fake-connect, no-thread, no-store, and no-network.
