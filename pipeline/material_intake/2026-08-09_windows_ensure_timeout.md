# Material Intake - Windows CryptoTrader ensure timeout

## Source

- Date: 2026-08-09
- Source type: `screenshot`
- Source path or reference: user-provided PyInstaller error dialog
- User request: diagnose and repair the 120-second `crypto_desk.py --ensure` failure
- Sensitivity: `private`

## Source Summary

- Key point: the windowed EXE crashed after a child control command exceeded 120 seconds.
- Evidence: the dialog identified `subprocess.TimeoutExpired`, the exact command, and
  `desktop/windows/crypto_trader.py` as the waiting caller.
- Limits or uncertainty: the screenshot did not contain child stdout/stderr or process
  state after failure; those were reconstructed from code, read-only process probes,
  Python Windows handle semantics, and isolated regression tests.

## Project Relevance

- Active Phase fit: Windows desktop lifecycle completion in checklist item 23.
- Affected modules or docs: `desktop/windows/crypto_trader.py`, `scripts/ops/crypto_desk.py`,
  `scripts/ops/win_process.py`, `scripts/ops/crypto_ctl.py`, Windows lifecycle tests.
- Existing local pattern to reuse: `auto_trade.infra.process_lock.ProcessLease`.
- Conflicts with current code or policy: live bot/desk startup required explicit approval,
  so verification used read-only probes, mocked failures, isolated child processes, and
  EXE self-test only.

## Extracted Ideas

| ID | Idea | Evidence From Source | Expected Benefit | Risk / Safety Concern | Verification Needed | Routing |
|---|---|---|---|---|---|---|
| MI-001 | Close unrelated Windows handles at every long-lived spawn boundary | Exact 120s capture wait plus `close_fds=False` | Prevent parent pipe EOF stalls | Preserve explicit log stdio | Mock contract + real sleeping-grandchild test | `apply now` |
| MI-002 | Express readiness as one absolute deadline | Nested 3s probe inside nominal 10s loop | Truthful bounded startup | False timeout if probe budget too small | Deterministic fake-clock test | `apply now` |
| MI-003 | Version desktop ownership across close/reopen | Detached old teardown can target current 9103 listener | Prevent newly reopened desk loss | Cross-process TOCTOU | Owner-token + process-lease regression | `apply now` |

## Apply Now

- Idea: all three extracted lifecycle fixes plus windowed failure logging and optional
  autostart fail-soft behavior.
- Files to inspect first: Windows shell, desk ensure/teardown, process helper, bot spawn.
- Files to change: the four modules above, their focused tests, README/checklist/session evidence.
- Tests / checks: py_compile, Windows lifecycle/process-lock pytest group, PyInstaller build,
  EXE self-test, repository-wide same-class searches.

## Registry Candidates

- Candidate title: none; this is a closed regression in an existing checklist item.
- Suggested impact: `High`
- Suggested target Phase: current Windows completion slice.
- Why it belongs there: lifecycle correctness is part of the existing desktop contract.

## Deferred To Phase

- Deferred idea: none.
- Target Phase: n/a
- Prerequisite: n/a
- Reason for deferral: n/a

## Rejected / Not Useful

- Rejected idea: simply increase the outer 120-second timeout.
- Reason: it leaves inherited handles, false readiness arithmetic, and reopen races intact.

## Follow-Up Questions

- Question: none required for the code repair; a visible GUI launch remains an explicit
  operator action under the runtime-start approval boundary.
- Why it matters: the automated self-test intentionally does not start port 9103 or the bot.

## Promotion Log

- REGISTRY updated: `no`
- IMP detail file created: `no`
- PHASE.md updated: `no`
- Session result referencing this intake: `pipeline/results/session_20260808_windows_desktop_port.md`

## 2026-08-09 display sizing follow-up

- Symptom: the app opened against a screen corner and exceeded the laptop work area.
- Read-only display evidence: physical panel `2560x1600`, Windows DPI 144 (150%), logical
  work area `1707x1019` after the taskbar.
- Root cause: the shell requested `1760x1040` logical pixels; pywebview WinForms multiplies
  logical dimensions by 1.5, producing `2640x1560`, wider than the physical panel and larger
  than the logical work area. Windows therefore clamped the oversized form to an edge.
- Applied: start maximized against the OS work area; restore at `1280x800`, minimum `800x560`.
- Verification: mocked native-window contract, local pywebview 6.2.1 DPI path inspection,
  targeted Windows/direction/process group, EXE rebuild and self-test. Visible launch remains
  an operator action because it starts the desk lifecycle.
